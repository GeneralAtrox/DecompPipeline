# Part of machine_setup.ps1: machine_setup.py source() puts this text at its #FOUND_HERE line, so it travels in the same stdin. Never run alone. ASCII only.
# What a machine that was set up before this tool already has. Its Ghidra, JDK, vcpkg and 7-Zip are taken from where the kit's own machine
# stage finds them (onboard_stages.sibling_configs, onboard_sat.machine_settings: a checkout's config.local.json in, beside or above the
# kit folder), so the check and the stage agree. MAGNUS, 2026-12-05: every tool the raw C route needs was there (its own tools folder, named by
# the config.local.json of its checkout) and the check called five of them missing, because it looked only in the folders its own
# install makes. Also here: the probes that are not tools (scheduled tasks, RAM, the disk-grow question) and the tools only some routes need.
# Nearest existing: machine_setup.ps1 Test-* (one fixed layout; that file is at its 400-line limit) - these look things up, they install nothing.
$GrowS = 20  # the disk-grow answer is awaited this long once every other probe has answered (MAGNUS: none in 80 s, and the whole check timed out)
$Optional = @('7-zip', 'build-tools', 'ghidra-x86')  # only some routes need them: 7-Zip unpacks a packed disc from a bucket; ninja and cmake build the kit for a boot test

function Get-KitConfigs {
    # the config.local.json files the machine stage reads from a checkout in $KitDir: its own first, then those of up to three folders
    # above it (never a drive's root), each searched by sibling_configs' patterns, newest first
    $found = @{}
    $own = "$KitDir\config.local.json"
    $d = $KitDir
    for ($i = 0; $i -lt 3; $i++) {
        $d = Split-Path $d -Parent
        if (-not $d -or -not (Split-Path $d -Parent)) { break }
        foreach ($p in 'config.local.json', '*\config.local.json', '*\dp\config.local.json', '*\*\dp\config.local.json', '*\*\config.local.json') {
            foreach ($f in @(Get-Item (Join-Path $d $p) -ErrorAction SilentlyContinue)) { $found[$f.FullName] = $f.LastWriteTimeUtc }
        }
    }
    $rest = @($found.Keys | Where-Object { $_ -ne $own } | Sort-Object { $found[$_] } -Descending)
    if (Test-Path $own) { return @($own) + $rest }
    return $rest
}

function Get-Found([string]$Key, [string]$Probe) {
    # the first value of $Key in those files that is there ($Probe: a path inside it that must exist; '' for a file), or ''
    foreach ($f in (Get-KitConfigs)) {
        try { $v = [string](Get-Content $f -Raw | ConvertFrom-Json).$Key } catch { continue }
        if (-not $v) { continue }
        $v = $v.Replace('/', '\').TrimEnd('\')
        $at = if ($Probe) { Join-Path $v $Probe } else { $v }
        if (Test-Path $at) { return $v }
    }
    return ''
}

function Get-Home([string]$Kind) {
    # this machine's Ghidra, JDK or vcpkg folder: this tool's own when it is there, else the one a checkout's settings name, else this
    # tool's own again (where its install will put it)
    $fixed = @{ ghidra = "$Tools\$GhidraName"; jdk = "$Tools\$JdkName"; vcpkg = "$Tools\vcpkg" }[$Kind]
    $key, $probe = @{ ghidra = 'ghidra_home', 'support\analyzeHeadless.bat'; jdk = 'java_home', 'bin\java.exe'; vcpkg = 'vcpkg', 'scripts\buildsystems\vcpkg.cmake' }[$Kind]
    if (Test-Path (Join-Path $fixed $probe)) { return $fixed }
    $f = Get-Found $key $probe
    if ($f) { return $f }
    return $fixed
}

function Test-Config {
    # the kit's settings as this tool's install writes them; or, on a machine set up another way, every key the machine stage needs
    # found where that stage looks (it writes them into the checkout's own config.local.json at its first run)
    $f = "$Root\config.local.json"
    if (Test-Path $f) {
        try { $c = Get-Content $f -Raw | ConvertFrom-Json } catch { $c = $null }
        $same = [bool]$c
        foreach ($kv in (Get-WantedConfig).GetEnumerator()) { if (-not $c -or $c.($kv.Key) -ne $kv.Value) { $same = $false } }
        if ($same -and (Test-Path $Games)) { return 'config.local.json' }
    }
    if ((Get-Found 'ghidra_home' 'support\analyzeHeadless.bat') -and (Get-Found 'java_home' 'bin\java.exe') -and (Get-Found 'vcvars' '') -and
        (Get-Found 'vcpkg' 'scripts\buildsystems\vcpkg.cmake')) { return 'found in a checkout on this machine' }
    return $null
}

function Test-BuildTools {
    # ninja and cmake where a kit build finds them: on the PATH, or beside Python 3.12 (pip's Scripts folder, which the build stages add
    # for themselves: onboard_dc_boot.scripts_on_path)
    $py = Get-PyHome
    $out = @()
    foreach ($n in 'ninja', 'cmake') {
        $c = Get-Command "$n.exe" -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        $at = if ($c) { $c.Source } elseif ($py -and (Test-Path "$($py.Home)\Scripts\$n.exe")) { "$($py.Home)\Scripts\$n.exe" } else { $null }
        if (-not $at) { return $null }
        $out += "$n $at"
    }
    return ($out -join ' ')
}

function Get-TaskStates {  # one scheduled-task query for both tasks: "<idle minutes or off> <spot on/off>"
    $ts = @(Get-ScheduledTask -TaskName $IdleTask, 'DecompPipeline-SpotWatch' -ErrorAction SilentlyContinue)
    $idle = 'off'
    $t = $ts | Where-Object { $_.TaskName -eq $IdleTask } | Select-Object -First 1
    if ($t -and ($t.Actions[0].Arguments -match '-Minutes (\d+)')) { $idle = $Matches[1] }
    return "$idle $(if ($ts | Where-Object { $_.TaskName -eq 'DecompPipeline-SpotWatch' }) { 'on' } else { 'off' })"
}

function Get-RamGb {
    try { Add-Type -AssemblyName Microsoft.VisualBasic; $b = (New-Object Microsoft.VisualBasic.Devices.ComputerInfo).TotalPhysicalMemory }
    catch { $b = (Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory }
    return [string][math]::Round($b / 1GB, 1)
}

function Get-GrowGb {
    # GB a rented server's C: could still grow into (its disk is bigger than the image's partition); '0' when it cannot be read
    try { return [string][math]::Round(((Get-PartitionSupportedSize -DriveLetter C).SizeMax - (Get-Partition -DriveLetter C).Size) / 1GB, 1) } catch { return '0' }
}

function Test-OnlyGrowLeft($Pending, $T0) {
    return ($Pending.Count -eq 1 -and $Pending[0][0] -eq 'grow' -and ((Get-Date) - $T0).TotalSeconds -gt $GrowS)
}
