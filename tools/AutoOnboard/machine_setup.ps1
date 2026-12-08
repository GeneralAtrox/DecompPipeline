# The Windows side of tools/AutoOnboard/machine_setup.py: sent over ssh stdin and run by Windows PowerShell 5.1
# (powershell -Command "& ([ScriptBlock]::Create([Console]::In.ReadToEnd())) -Mode check").
# ASCII only. Modes: check (read-only), start (write this script to disk and run it detached as the job),
# status (job state and new log lines), job (the install itself, run by start), probe (one of check's probes, run by check
# in its own runspace so they all go at once: a just-started cloud server reads each file cold, and in turn they took minutes).
# Nearest existing: tools/AutoOnboard/onboard_sat.py MACHINE_KEYS (the same six config.local.json keys, found not made).
param([string]$Mode = 'check', [int]$LogFrom = 0, [int]$Minutes = 0, [string]$Probe = '')
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$Drive = $env:SystemDrive
$RecKit = ''; $RecGames = ''  # this machine's kit and games folders as its record names them (machine_setup.py --kit --games writes them at the next line); empty: the layouts below
#RECORD_HERE
$Dpx = (-not $RecKit) -and (Test-Path "$Drive\dpx")  # a build box that keeps its work in <drive>\dpx (out of the virus scanner's way): the kit's folders are under it
$Root = if ($RecKit -match '^(.+)\\.work\[^\]+$') { $Matches[1] } elseif ($RecKit) { Split-Path $RecKit -Parent } elseif ($Dpx) { "$Drive\dpx\DecompPipeline" } else { "$Drive\Projects\DecompPipeline" }  # a recorded kit folder: the folder it is a checkout of or in (laptop2, 2026-12-05: tools under its D: projects folder were looked for under the dpx folder of C:)
$Setup = "$Root\.work\setup"
$Tools = "$Root\.work\tools"
$Games = if ($RecGames) { $RecGames } elseif ($Dpx) { "$Root\games" } else { "$Drive\Projects\Phangrade\Integrations" }
$KitDir = if ($RecKit) { $RecKit } elseif ($Dpx) { "$Root\gm" } else { "$Root\.work\gm" }
$Log = "$Setup\install.log"
$DoneFile = "$Setup\done.json"
$PidFile = "$Setup\job.pid"
$Own = $MyInvocation.MyCommand.ScriptBlock.ToString()
$Vs = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\2022\BuildTools"
$Kits = "${env:ProgramFiles(x86)}\Windows Kits\10"
$SdkVer = '10.0.28000.0'
$JdkName = 'jdk-21.0.12.1+1'
$GhidraName = 'ghidra_12.1.2_PUBLIC'
$VcpkgRev = 'ea1a7396b05637a53bf23c078647ecc0edee4b80'
$Pins = @('numpy==2.5.4', 'Pillow==13.0.0', 'networkx==3.7', 'psutil==7.2.2', 'pycparser==3.12', 'zstandard==0.25.0')
$Steps = 11
$ProbeS = 85  # check: each probe's answer is awaited this long in all (machine_setup.py's ssh call allows 120 s)
$IdleDir = "$Root\.work\idle-stop"
$IdleTask = 'DecompPipeline-IdleStop'
#IDLE_SCRIPT_HERE
#FOUND_HERE

function Update-SessionPath {
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
}

function Invoke-Cmd([string]$Line) {
    $o = & cmd.exe /c "$Line 2>&1"
    $script:Rc = $LASTEXITCODE
    return (($o | Out-String).Trim())
}

# ---------------------------------------------------------------------------------------------- what is there
# The checks read files and the registry; a program is started only when those cannot answer (a cold disk makes each start slow).
function Get-PyHome {
    foreach ($k in 'HKLM:\SOFTWARE\Python\PythonCore\3.12', 'HKCU:\SOFTWARE\Python\PythonCore\3.12') {
        $p = (Get-ItemProperty "$k\InstallPath" -ErrorAction SilentlyContinue).'(default)'
        if ($p -and (Test-Path (Join-Path $p 'python.exe'))) { return @{ Home = $p.TrimEnd('\'); Version = (Get-ItemProperty $k -ErrorAction SilentlyContinue).Version } }
    }
    return $null
}

function Test-PythonRun { $o = Invoke-Cmd 'py -3.12 -V'; if ($script:Rc -eq 0 -and $o -match '^Python (3\.12\.\d+)$') { return $Matches[1] }; return $null }

function Test-Python {
    $h = Get-PyHome
    if ($h -and (Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue)) {
        if ("$($h.Version)" -match '^(3\.12\.\d+)$') { return $Matches[1] }
        $v = (Get-Item (Join-Path $h.Home 'python.exe')).VersionInfo.ProductVersion
        if ("$v" -match '^(3\.12\.\d+)') { return $Matches[1] }
    }
    return (Test-PythonRun)
}

function Get-DistInfo {
    # name -> version of the packages installed for Python 3.12 (their *.dist-info folders), or $null when there is no folder to read
    $h = Get-PyHome
    if (-not $h) { return $null }
    $have = @{}
    foreach ($d in "$($h.Home)\Lib\site-packages", "$env:APPDATA\Python\Python312\site-packages") {
        foreach ($i in (Get-ChildItem $d -Directory -Filter '*.dist-info' -ErrorAction SilentlyContinue)) {
            if ($i.Name -match '^(.+)-([^-]+)\.dist-info$') { $have[($Matches[1].ToLower() -replace '[-_.]+', '-')] = $Matches[2] }
        }
    }
    if ($have.Count -eq 0) { return $null }
    return $have
}

function Test-Packages {
    $have = Get-DistInfo
    if (-not $have) {  # no folder to read: ask pip (slow on a cold disk, so only here)
        $o = Invoke-Cmd 'py -3.12 -m pip list --format=freeze'
        if ($script:Rc -ne 0) { return $null }
        $have = @{}
        foreach ($l in ($o -split "`n")) { if ($l -match '^([^=\s]+)==(\S+)') { $have[($Matches[1].ToLower() -replace '[-_.]+', '-')] = $Matches[2] } }
    }
    foreach ($p in $Pins) { $n, $v = $p.ToLower() -split '=='; if ($have[$n] -ne $v) { return $null } }
    return "numpy $($have['numpy']) Pillow $($have['pillow'])"
}

function Test-Git {
    $c = Get-Command git.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($c) { $v = "$($c.FileVersionInfo.ProductVersion)".Trim(); if ($v) { return $v } }
    $o = Invoke-Cmd 'git --version'; if ($script:Rc -eq 0 -and $o -match 'git version (\S+)') { return $Matches[1] }; return $null
}

function Test-SevenZip {
    $f = "$env:ProgramFiles\7-Zip\7z.exe"; if (-not (Test-Path $f)) { $f = Get-Found 'sevenzip' '' }
    if ($f -and (Test-Path $f)) { return (Get-Item $f).VersionInfo.ProductVersion }
    return $null
}

function Test-Jdk { $h = Get-Home 'jdk'; if (Test-Path "$h\bin\java.exe") { return ((Split-Path $h -Leaf) -replace '^jdk-', '') }; return $null }
function Test-Ghidra { $h = Get-Home 'ghidra'; if (((Split-Path $h -Leaf) -eq $GhidraName) -and (Test-Path "$h\support\analyzeHeadless.bat")) { return ($GhidraName -replace '^ghidra_|_PUBLIC$', '') }; return $null }

function Test-GhidraPpc { $f = "$(Get-Home 'ghidra')\Ghidra\Processors\PowerPC\data\languages\ppc.ldefs"; if ((Test-Path $f) -and (Select-String -Path $f -SimpleMatch -Quiet 'id="PowerPC:BE:64:64-32addr"')) { return 'PowerPC:BE:64:64-32addr' }; return $null }  # Xbox 360 / GameCube: stock in Ghidra, only confirmed
function Test-GhidraX86 { $f = "$(Get-Home 'ghidra')\Ghidra\Processors\x86\data\languages\x86.ldefs"; if ((Test-Path $f) -and (Select-String -Path $f -SimpleMatch -Quiet 'id="x86:LE:32:default"')) { return 'x86:LE:32:default' }; return $null }  # original Xbox second key: stock, optional
function Test-Msvc {
    $d = Get-ChildItem "$Vs\VC\Tools\MSVC" -Directory -ErrorAction SilentlyContinue | Where-Object { $_.Name -like '14.44.*' } | Select-Object -First 1
    if ($d -and (Test-Path "$Vs\VC\Auxiliary\Build\vcvars64.bat") -and (Test-Path "$Vs\VC\Auxiliary\Build\vcvars32.bat")) { return $d.Name }
    return $null
}

function Test-WinSdk {
    foreach ($p in "Include\$SdkVer\ucrt\stdio.h", "Lib\$SdkVer\um\x64\kernel32.lib", "Lib\$SdkVer\um\x86\kernel32.lib", "Lib\$SdkVer\ucrt\x86\ucrt.lib") {
        if (-not (Test-Path "$Kits\$p")) { return $null }
    }
    return $SdkVer
}

function Test-Vcpkg {
    $h = Get-Home 'vcpkg'  # a vcpkg found in a checkout's settings counts as the machine stage counts it: by its cmake file
    if ((Test-Path "$h\scripts\buildsystems\vcpkg.cmake") -and (($h -ne "$Tools\vcpkg") -or (Test-Path "$h\vcpkg.exe"))) { return $(if ($h -eq "$Tools\vcpkg") { $VcpkgRev.Substring(0, 8) } else { 'found' }) }
    return $null
}

function Get-WantedConfig {
    return [ordered]@{
        ghidra_home = (Get-Home 'ghidra').Replace('\', '/')
        java_home   = (Get-Home 'jdk').Replace('\', '/')
        vcvars      = "$Vs\VC\Auxiliary\Build\vcvars64.bat".Replace('\', '/')
        vcvars_args = "$SdkVer -vcvars_ver=14.44"
        vcpkg       = (Get-Home 'vcpkg').Replace('\', '/')
        sevenzip    = "$env:ProgramFiles\7-Zip\7z.exe".Replace('\', '/')
    }
}

$ToolProbes = [ordered]@{ 'python' = 'Test-Python'; 'python-packages' = 'Test-Packages'; 'git' = 'Test-Git'; '7-zip' = 'Test-SevenZip';
    'jdk' = 'Test-Jdk'; 'ghidra' = 'Test-Ghidra'; 'ghidra-ppc' = 'Test-GhidraPpc'; 'ghidra-x86' = 'Test-GhidraX86'; 'msvc' = 'Test-Msvc'; 'windows-sdk' = 'Test-WinSdk'; 'vcpkg' = 'Test-Vcpkg'; 'build-tools' = 'Test-BuildTools'; 'config' = 'Test-Config' }
$MoreProbes = [ordered]@{ 'tasks' = 'Get-TaskStates'; 'ram' = 'Get-RamGb'; 'grow' = 'Get-GrowGb' }

function Get-Probes {
    # every probe at once, each in its own runspace of this process (this script again, -Mode probe); a probe with no answer
    # within $ProbeS is named in .slow, never reported missing (on a just-started server it is still reading its disk).
    # .secs holds each probe's own seconds (when it answered), for the check's timing line.
    Update-SessionPath  # the process's PATH: the runspaces share it
    $all = @($ToolProbes.Keys) + @($MoreProbes.Keys)
    $pool = [RunspaceFactory]::CreateRunspacePool(1, $all.Count)
    $pool.Open()
    $t0 = Get-Date
    $jobs = foreach ($n in $all) {
        $ps = [PowerShell]::Create(); $ps.RunspacePool = $pool
        [void]$ps.AddScript($Own).AddParameter('Mode', 'probe').AddParameter('Probe', $n)
        , @($n, $ps, $ps.BeginInvoke())
    }
    $out = @{ slow = @(); secs = [ordered]@{} }
    $end = $t0.AddSeconds($ProbeS)
    $pending = [Collections.ArrayList]@($jobs)
    while ($pending.Count -and (Get-Date) -lt $end -and -not (Test-OnlyGrowLeft $pending $t0)) {  # in the order they finish, so each one's seconds are its own
        foreach ($j in @($pending)) {
            if (-not $j[2].IsCompleted) { continue }
            try { $r = @($j[1].EndInvoke($j[2])); $out[$j[0]] = if ($r.Count) { [string]$r[-1] } else { $null } } catch { $out[$j[0]] = $null }
            $out.secs[$j[0]] = [math]::Round(((Get-Date) - $t0).TotalSeconds, 1)
            $j[1].Dispose(); $pending.Remove($j)
        }
        if ($pending.Count) { Start-Sleep -Milliseconds 100 }
    }
    foreach ($j in $pending) { $out.slow += $j[0]; [void]$j[1].BeginStop($null, $null) }
    if (-not $pending.Count) { $pool.Close() }
    return $out
}

function Get-Tests {
    Update-SessionPath
    return @($ToolProbes.GetEnumerator() | ForEach-Object { , @($_.Key, (& $_.Value)) })
}

function Get-IdleMinutes {
    $t = Get-ScheduledTask -TaskName $IdleTask -ErrorAction SilentlyContinue
    if ($t -and ($t.Actions[0].Arguments -match '-Minutes (\d+)')) { return $Matches[1] }
    return 'off'
}

function Set-IdleStop([int]$N) {
    New-Item -ItemType Directory -Force -Path $IdleDir | Out-Null
    [IO.File]::WriteAllText("$IdleDir\idle_stop.ps1", $IdleScript, [Text.Encoding]::ASCII)
    $a = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$IdleDir\idle_stop.ps1`" -Minutes $N"
    $t = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Days 9999)
    $p = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
    $s = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 4) -MultipleInstances IgnoreNew -StartWhenAvailable
    Register-ScheduledTask -TaskName $IdleTask -Action $a -Trigger $t -Principal $p -Settings $s -Force | Out-Null
    "IDLE $(Get-IdleMinutes)"
}

function Write-Tests {
    $t0 = Get-Date
    $r = Get-Probes
    foreach ($n in $ToolProbes.Keys) { if ($r.slow -contains $n) { "TOOL slow $n" } elseif ($r[$n]) { "TOOL ok $n $($r[$n])" } elseif ($Optional -contains $n) { "TOOL optional $n" } else { "TOOL missing $n" } }
    $free = [math]::Round((Get-PSDrive C).Free / 1GB, 1); $grow = if ($r['grow']) { $r['grow'] } else { 0 }
    $idle, $spot = if ($r['tasks']) { $r['tasks'] -split ' ' } else { 'off', 'off' }
    "IDLE $idle"
    "SPOT $spot"
    $ram = if ($r['ram']) { " ram_gb=$($r['ram'])" } else { '' }
    "HOST free_gb=$free grow_gb=$grow cores=$([Environment]::ProcessorCount)$ram kit_dir=$($KitDir.Replace('\', '/')) games_dir=$($Games.Replace('\', '/'))"
    "PROBES " + (($r.secs.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value)" }) -join ' ')
    "CHECK seconds=$([int]((Get-Date) - $t0).TotalSeconds) slow=$($r.slow -join ',')"
}

# ---------------------------------------------------------------------------------------------- the job
function Write-Log([string]$m) { Add-Content -Path $Log -Value ("{0} {1}" -f (Get-Date -Format 'HH:mm:ss'), $m) -Encoding ASCII }
function Write-Step([int]$n, [string]$t) { Write-Log "step $n of ${Steps}: $t" }

function Get-Verified([string]$Url, [string]$File, [string]$Sha, [string]$Subject) {
    $dest = Join-Path $Setup $File
    for ($i = 1; $i -le 3; $i++) {
        try { Invoke-WebRequest -Uri $Url -OutFile $dest -UseBasicParsing -TimeoutSec 3000; break }
        catch { Write-Log "download try $i failed: $($_.Exception.Message)"; if ($i -eq 3) { throw }; Start-Sleep 10 }
    }
    if ($Sha) {
        $h = (Get-FileHash $dest -Algorithm SHA256).Hash
        if ($h -ne $Sha.ToUpper()) { Remove-Item $dest -Force; throw "SHA-256 of $File is $h, not the published $Sha" }
        Write-Log "sha256 ok $File"
    }
    if ($Subject) {
        $s = Get-AuthenticodeSignature $dest
        if ($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch $Subject) {
            Remove-Item $dest -Force; throw "signature of $File is $($s.Status), signer $($s.SignerCertificate.Subject)"
        }
        Write-Log "authenticode ok $File ($Subject)"
    }
    return $dest
}

function Invoke-Installer([string]$File, [string]$InstallArgs, [string]$What) {
    $p = Start-Process -FilePath $File -ArgumentList $InstallArgs -Wait -PassThru
    Write-Log "$What installer exit $($p.ExitCode)"
    if ($p.ExitCode -eq 3010) { $script:Reboot = $true } elseif ($p.ExitCode -ne 0) { throw "$What installer exited $($p.ExitCode)" }
    Remove-Item $File -Force -ErrorAction SilentlyContinue
}

function Expand-Pinned([string]$Zip, [string]$Name) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $tmp = "$Tools\_x_$Name"
    if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }
    [IO.Compression.ZipFile]::ExtractToDirectory($Zip, $tmp)
    $inner = Get-ChildItem $tmp -Directory | Select-Object -First 1
    if ($inner.Name -ne $Name) { throw "$Zip holds $($inner.Name), expected $Name" }
    Move-Item $inner.FullName "$Tools\$Name"
    Remove-Item $tmp -Recurse -Force
    Remove-Item $Zip -Force
}

function Install-Job {
    $script:Reboot = $false
    $t0 = Get-Date
    $changed = $false
    New-Item -ItemType Directory -Force -Path $Setup, $Tools, "$Root\.work\tmp", $Games | Out-Null
    $env:TEMP = "$Root\.work\tmp"; $env:TMP = $env:TEMP
    Write-Step 1 'making the folders'
    Update-SessionPath

    Write-Step 2 'Python 3.12'
    if (Test-Python) { Write-Log 'already there' } else {
        $f = Get-Verified 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe' 'python-3.12.10-amd64.exe' '' 'Python Software Foundation'
        Invoke-Installer $f '/quiet InstallAllUsers=1 PrependPath=1 Include_launcher=1 Include_test=0 Include_doc=0 Shortcuts=0' 'Python'
        $changed = $true; Update-SessionPath
    }
    Write-Step 3 'Python packages (numpy, Pillow, networkx, psutil, pycparser, zstandard, ninja, cmake)'
    if ((Test-Packages) -and (Test-BuildTools)) { Write-Log 'already there' } else {
        $o = Invoke-Cmd ('py -3.12 -m pip install --no-input --disable-pip-version-check ' + ($Pins -join ' ') + ' ninja cmake')
        Write-Log $o
        if ($script:Rc -ne 0) { throw "pip install exited $($script:Rc)" }
        $changed = $true
    }
    Write-Step 4 'Git for Windows'
    if (Test-Git) { Write-Log 'already there' } else {
        $f = Get-Verified 'https://github.com/git-for-windows/git/releases/download/v2.56.0.windows.3/Git-2.56.0.3-64-bit.exe' 'Git-2.56.0.3-64-bit.exe' 'dc6d3db061999136e139f31376c5582a9ed6f36a4ea12f15e54ad7fa2bfc0bf2' ''
        Invoke-Installer $f "/VERYSILENT /NORESTART /NOCANCEL /SP- /SUPPRESSMSGBOXES /LOG=$Setup\git.log" 'Git'
        $changed = $true; Update-SessionPath
    }
    Write-Step 5 '7-Zip'
    if (Test-SevenZip) { Write-Log 'already there' } else {
        $f = Get-Verified 'https://www.7-zip.org/a/7z2606-x64.exe' '7z2606-x64.exe' '9b697f65ecc2d9b0152f5ee96d72dde522a7827690349d9307935dacf40f42ec' ''
        Invoke-Installer $f '/S' '7-Zip'
    }
    Write-Step 6 'Java 21 (Temurin)'
    if (Test-Jdk) { Write-Log 'already there' } else {
        $z = Get-Verified 'https://github.com/adoptium/temurin21-binaries/releases/download/jdk-21.0.12.1%2B1/OpenJDK21U-jdk_x64_windows_hotspot_21.0.12.1_1.zip' 'jdk.zip' 'f9d6e191ab098c0d416e7d588a24420a8621cd2f4720dab2459b8b7b2d2d8b4e' ''
        Expand-Pinned $z $JdkName
    }
    Write-Step 7 'Ghidra 12.1.2'
    if (Test-Ghidra) { Write-Log 'already there' } else {
        $z = Get-Verified 'https://github.com/NationalSecurityAgency/ghidra/releases/download/Ghidra_12.1.2_build/ghidra_12.1.2_PUBLIC_20260605.zip' 'ghidra.zip' 'b62e81a0390618466c019c60d8c2f796ced2509c4c1aea4a37644a77272cf99d' ''
        Expand-Pinned $z $GhidraName
    }
    if (-not (Test-GhidraPpc)) { throw 'Ghidra has no PowerPC:BE:64:64-32addr language (the Xbox 360 target needs it)' }
    Write-Step 8 'Visual Studio 2022 Build Tools, C++ 14.44 (the longest step)'
    if (Test-Msvc) { Write-Log 'already there' } else {
        $f = Get-Verified 'https://aka.ms/vs/17/release/vs_BuildTools.exe' 'vs_BuildTools.exe' '' 'Microsoft Corporation'
        Invoke-Installer $f '--quiet --wait --norestart --nocache --add Microsoft.VisualStudio.Component.VC.Tools.x86.x64 --add Microsoft.VisualStudio.Component.VC.14.44.17.14.x86.x64' 'Build Tools'
    }
    Write-Step 9 'Windows SDK 10.0.28000'
    if (Test-WinSdk) { Write-Log 'already there' } else {
        $f = Get-Verified 'https://go.microsoft.com/fwlink/?linkid=2366211' 'winsdksetup.exe' '' 'Microsoft Corporation'
        Invoke-Installer $f "/quiet /norestart /log $Setup\sdk.log /features OptionId.DesktopCPPx64 OptionId.DesktopCPPx86" 'Windows SDK'
        for ($i = 0; $i -lt 60 -and -not (Test-WinSdk); $i++) { Start-Sleep 10 }
    }
    Write-Step 10 'vcpkg (for the kit build)'
    if (Test-Vcpkg) { Write-Log 'already there' } else {
        $env:GIT_TERMINAL_PROMPT = '0'
        if (-not (Test-Path "$Tools\vcpkg\.git")) {
            $o = Invoke-Cmd "git clone --quiet https://github.com/microsoft/vcpkg `"$Tools\vcpkg`""; Write-Log $o
            if ($script:Rc -ne 0) { throw "git clone vcpkg exited $($script:Rc)" }
        }
        $o = Invoke-Cmd "git -C `"$Tools\vcpkg`" checkout --quiet --detach $VcpkgRev"; Write-Log $o
        if ($script:Rc -ne 0) { throw "git checkout vcpkg exited $($script:Rc)" }
        $o = Invoke-Cmd "`"$Tools\vcpkg\bootstrap-vcpkg.bat`" -disableMetrics"; Write-Log $o
        if ($script:Rc -ne 0) { throw "vcpkg bootstrap exited $($script:Rc)" }
    }
    Write-Step 11 "writing the kit's machine settings and clearing the downloads"
    $f = "$Root\config.local.json"
    $cfg = [ordered]@{}
    if (Test-Path $f) { $old = Get-Content $f -Raw | ConvertFrom-Json; foreach ($p in $old.PSObject.Properties) { $cfg[$p.Name] = $p.Value } }
    foreach ($kv in (Get-WantedConfig).GetEnumerator()) { $cfg[$kv.Key] = $kv.Value }
    [IO.File]::WriteAllText($f, (($cfg | ConvertTo-Json) + "`n"), (New-Object Text.UTF8Encoding $false))
    Get-ChildItem $Setup -File | Where-Object { $_.Name -notmatch '^(install\.log|done\.json|job\.pid|job\.ps1)$' } | Remove-Item -Force -ErrorAction SilentlyContinue
    $secs = [int]((Get-Date) - $t0).TotalSeconds
    return @{ ok = $true; seconds = $secs; reboot = $script:Reboot; path_changed = $changed }
}

function Get-JobState {
    if (Test-Path $DoneFile) { return 'done' }
    if (Test-Path $PidFile) {
        $id = [int](Get-Content $PidFile -Raw)
        if (Get-Process -Id $id -ErrorAction SilentlyContinue) { return 'running' }
        return 'died'
    }
    return 'none'
}

if ($Mode -eq 'check') { Write-Tests }
elseif ($Mode -eq 'probe') {
    $f = if ($ToolProbes.Contains($Probe)) { $ToolProbes[$Probe] } else { $MoreProbes[$Probe] }
    if ($f) { try { & $f } catch { $null } }
}
elseif ($Mode -eq 'idle-on') { Set-IdleStop $Minutes }
elseif ($Mode -eq 'idle-off') {
    Unregister-ScheduledTask -TaskName $IdleTask -Confirm:$false -ErrorAction SilentlyContinue
    Remove-Item $IdleDir -Recurse -Force -ErrorAction SilentlyContinue
    "IDLE $(Get-IdleMinutes)"
}
elseif ($Mode -eq 'grow') { Resize-Partition -DriveLetter C -Size (Get-PartitionSupportedSize -DriveLetter C).SizeMax; "GROWN free_gb=$([math]::Round((Get-Volume -DriveLetter C).SizeRemaining / 1GB, 1))" }
elseif ($Mode -eq 'idle-dry') { & "$IdleDir\idle_stop.ps1" -Minutes $Minutes -WhatIf }
elseif ($Mode -eq 'start') {
    New-Item -ItemType Directory -Force -Path $Setup | Out-Null; $st = Get-JobState
    if ($st -eq 'running') { 'STATE running'; return }
    Remove-Item $DoneFile, $PidFile, $Log -Force -ErrorAction SilentlyContinue
    [IO.File]::WriteAllText("$Setup\job.ps1", $Own, [Text.Encoding]::ASCII)
    $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
        CommandLine = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$Setup\job.ps1`" -Mode job"; CurrentDirectory = $Setup }
    if ($r.ReturnValue -ne 0) { "STATE failed-to-start $($r.ReturnValue)"; return }
    Set-Content $PidFile $r.ProcessId -Encoding ASCII
    'STATE started'
}
elseif ($Mode -eq 'status') {
    $st = Get-JobState; "STATE $st"
    if (Test-Path $Log) { $lines = @(Get-Content $Log); $lines | Select-Object -Skip $LogFrom | ForEach-Object { "LOG $_" }; "LOGEND $($lines.Count)" }
    if ($st -eq 'done') { "DONE " + (Get-Content $DoneFile -Raw).Trim() }
}
elseif ($Mode -eq 'job') {
    try { $res = Install-Job } catch { $res = @{ ok = $false; error = "$($_.Exception.Message)" }; Write-Log "FAILED: $($_.Exception.Message)" }
    [IO.File]::WriteAllText($DoneFile, ($res | ConvertTo-Json -Compress), (New-Object Text.UTF8Encoding $false))
    if ($res.ok -and $res.path_changed) {  # sshd keeps the PATH it started with: restart it so new sessions see git, py, ninja
        Start-Sleep 5; Restart-Service sshd
    }
}
