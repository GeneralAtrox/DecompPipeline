# "The server is being taken back" watcher for a rented AWS Spot server. machine_spot.py (machine_setup.py --spot-watch on) sends this file
# over ssh stdin and runs it with -Mode install: it copies itself to <Root>\.work\spot-watch and registers a scheduled task (SYSTEM, at start-up)
# that runs it with -Mode watch. Windows PowerShell 5.1, ASCII only.
#
# watch: every 5 s ask the instance metadata service (IMDSv2: PUT /latest/api/token, then GET /latest/meta-data/spot/instance-action with the
# token: 404 normally, JSON {"action":"stop|terminate|hibernate","time":"..."} two minutes before AWS takes the server; and
# /latest/meta-data/events/recommendations/rebalance, an earlier advisory). No metadata service (not AWS, or no route): it idles, one log line,
# a retry every 60 s, never an error loop. On a notice it
#   (a) writes <Root>\.work\spot-watch\note.json (action, AWS's time, noticed-at, machine name),
#   (b) asks the kit's jobs to stop: writes stop-request (tools/spot_stop.py workers finish what is in flight and end with exit 75); after
#       45 s, if one still runs, also the wave drivers' own STOP file (core/wave_ctl.py) in each user's profile (real AWS only),
#   (c) when the jobs have ended, or at 90 s (a job still there is ended by its recorded PID and its tree, never by name), writes "saved" into
#       the note (what was running, how it ended, the workers' counts) and exits.
# Test switches, never on by default: -NoticeFile PATH (the notice is read from that file; absent = no notice) and -NoticeUrl BASE (a stand-in
# metadata service). A rebalance advisory only writes state "warning" into the note and stops nothing.
# State and log live beside the idle-stop script, outside the kit checkout (a kit sync replaces the checkout): note.json, stop-request, ack\,
# watch.pid, spot-watch.log (capped at 1 MB).
# Nearest existing: tools/AutoOnboard/idle_stop.ps1 (the same scheduled-task pattern, shutdown on idle; it does not read AWS notices).
# Every path is absolute (a SYSTEM scheduled task starts in the Windows System32 folder): Root comes from -Root, else from this script's own place
# (<Root>\.work\spot-watch\spot_watch.ps1), else the system drive taken from the Windows folder; a root that is not absolute or is under
# Windows stops the script before anything is written. Strict mode 1: a variable that was never set is an error, not an empty string.
param([string]$Mode = 'watch', [string]$Root = '', [string]$Games = '', [string]$NoticeFile = '', [string]$NoticeUrl = '', [string]$Tag = '', [int]$GraceS = 90)
Set-StrictMode -Version 1
$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'
$SysDrive = [IO.Path]::GetPathRoot($env:windir).TrimEnd('\')
if (-not $Root) {
    $Root = "$SysDrive\Projects\DecompPipeline"
    if ($PSScriptRoot -match '^(?<r>[A-Za-z]:[\\].+)[\\][.]work[\\]spot-watch$') { $Root = $Matches['r'] }
}
if (-not $Games) { $Games = "$SysDrive\Projects\Phangrade\Integrations" }
foreach ($pth in @($Root, $Games)) {
    if ($pth -notmatch '^[A-Za-z]:[\\]' -or $pth -like "$env:windir*") { throw "spot_watch: refusing a folder that is not absolute or is under Windows: '$pth'" }
}
$Dir = "$Root\.work\spot-watch"
$Task = 'DecompPipeline-SpotWatch' + $Tag
$NoteF = "$Dir\note.json"
$Log = "$Dir\spot-watch.log"
$Own = $MyInvocation.MyCommand.ScriptBlock.ToString()
$Utf8 = New-Object Text.UTF8Encoding $false

function Write-Log([string]$m) {
    New-Item -ItemType Directory -Force -Path $Dir | Out-Null
    if ((Test-Path $Log) -and (Get-Item $Log).Length -gt 1MB) { $keep = Get-Content $Log -Tail 300; Set-Content $Log $keep -Encoding ASCII }
    Add-Content -Path $Log -Value ("{0} {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $m) -Encoding ASCII
}
function Save-Json([string]$Path, $Obj) {
    $tmp = "$Path.tmp"
    [IO.File]::WriteAllText($tmp, ($Obj | ConvertTo-Json -Depth 8), $Utf8)
    Move-Item -Force $tmp $Path
}
function Get-NoteObj { if (Test-Path $NoteF) { try { return (Get-Content $NoteF -Raw | ConvertFrom-Json) } catch { return $null } }; return $null }
function Get-Epoch { return [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() }

# one bounded http call; Code 0 = no answer at all
function Invoke-Http([string]$Method, [string]$Url, $Headers) {
    $r = @{ Code = 0; Body = '' }
    try {
        $q = [Net.HttpWebRequest]::Create($Url)
        $q.Method = $Method; $q.Timeout = 2000; $q.ReadWriteTimeout = 2000; $q.Proxy = $null
        foreach ($k in $Headers.Keys) { $q.Headers.Add($k, $Headers[$k]) }
        if ($Method -eq 'PUT') { $q.ContentLength = 0 }
        $s = $q.GetResponse()
    } catch [Net.WebException] { $s = $_.Exception.Response; if (-not $s) { return $r } } catch { return $r }
    try { $r.Code = [int]$s.StatusCode; $sr = New-Object IO.StreamReader($s.GetResponseStream()); $r.Body = $sr.ReadToEnd(); $sr.Close() } catch { } finally { $s.Close() }
    return $r
}

# ---------------------------------------------------------------------------------------------- what is running
function Get-Runs {
    # Game Monitor's runs on this machine: <Games>\*\*\.work\gm-runs\<id>.state.json with no end, whose supervisor (gm_runner.py) is alive
    $out = @()
    foreach ($f in @(Get-ChildItem "$Games\*\*\.work\gm-runs\*.state.json" -ErrorAction SilentlyContinue)) {
        try { $s = Get-Content $f.FullName -Raw | ConvertFrom-Json } catch { continue }
        if ($s.ended -or -not $s.runner) { continue }
        $rid = $f.Name -replace '\.state\.json$', ''
        $p = Get-CimInstance Win32_Process -Filter "ProcessId=$([int]$s.runner)" -ErrorAction SilentlyContinue
        if ($p -and $p.CommandLine -like '*gm_runner*' -and $p.CommandLine -like "*$rid*") { $out += [pscustomobject]@{ Id = $rid; Pid = [int]$s.runner; State = $f.FullName } }
    }
    return $out
}

function Invoke-Takeback($Notice, [string]$Kind) {
    $t0 = Get-Epoch
    $prev = Get-NoteObj
    if ($prev -and $prev.state -eq 'taken' -and $prev.action -eq $Notice.action -and $prev.aws_time -eq $Notice.time) { Write-Log 'notice already handled'; return }
    $note = [ordered]@{ state = 'taken'; action = [string]$Notice.action; aws_time = [string]$Notice.time; noticed_at = (Get-Date -Format 'o'); noticed_epoch = $t0
        machine = $env:COMPUTERNAME; saved = $null }
    Save-Json $NoteF $note
    Write-Log "NOTICE $($Notice.action) at $($Notice.time): note written"
    New-Item -ItemType Directory -Force -Path "$Dir\ack" | Out-Null
    $runs = @(Get-Runs)
    Save-Json "$Dir\stop-request" ([ordered]@{ at = $t0; action = [string]$Notice.action; reason = 'AWS is taking this server back' })
    Write-Log "stop requested: $($runs.Count) run(s): $(($runs | ForEach-Object { $_.Id }) -join ', ')"
    $test = [bool]($NoticeFile -or $NoticeUrl)
    $waveStop = $false
    while ($true) {
        $alive = @($runs | Where-Object { Get-Process -Id $_.Pid -ErrorAction SilentlyContinue })
        $el = (Get-Epoch) - $t0
        if (-not $alive.Count -or $el -ge $GraceS) { break }
        if ($el -ge 45 -and -not $waveStop -and -not $test) {
            $waveStop = $true
            foreach ($d in @(Get-ChildItem "$SysDrive\Users\*\AppData\Local\DecompPipeline\wave" -Directory -ErrorAction SilentlyContinue)) {
                [IO.File]::WriteAllText("$($d.FullName)\STOP", ("{0} spot-watch {1}`n" -f $t0, [guid]::NewGuid().ToString('N')), $Utf8)
            }
            Write-Log 'wave STOP file written'
        }
        Start-Sleep 1
    }
    $saved = @()
    foreach ($r in $runs) {
        $how = 'stopped by itself'
        if (Get-Process -Id $r.Pid -ErrorAction SilentlyContinue) {
            & taskkill.exe /PID $r.Pid /T /F 2>&1 | Out-Null
            $how = 'ended by its recorded process number after the grace time'
            Write-Log "run $($r.Id): ended by PID $($r.Pid) and its tree"
        }
        $st = $null; try { $st = Get-Content $r.State -Raw | ConvertFrom-Json } catch { }
        $saved += [ordered]@{ run = $r.Id; how = $how; rc = $(if ($st) { $st.rc } else { $null }); ended_cleanly = [bool]($st -and $st.ended) }
    }
    $acks = @()
    foreach ($f in @(Get-ChildItem "$Dir\ack\*.json" -ErrorAction SilentlyContinue)) {
        try { $a = Get-Content $f.FullName -Raw | ConvertFrom-Json; if ($a.at -ge $t0) { $acks += $a } } catch { }
    }
    $note.saved = [ordered]@{ at = (Get-Date -Format 'o'); seconds = ((Get-Epoch) - $t0); running = $saved; workers = $acks
        judged = [int](($acks | Measure-Object -Property judged -Sum).Sum); not_started = [int](($acks | Measure-Object -Property not_started -Sum).Sum) }
    Save-Json $NoteF $note
    Write-Log "saved: $($runs.Count) run(s), $($acks.Count) worker report(s); watcher done"
}

# ---------------------------------------------------------------------------------------------- the loop
function Start-Watch {
    New-Item -ItemType Directory -Force -Path $Dir | Out-Null
    Set-Content "$Dir\watch.pid" $PID -Encoding ASCII
    $source = if ($NoticeFile) { "test file $NoticeFile" } elseif ($NoticeUrl) { "test url $NoticeUrl" } else { 'instance metadata service' }  # not $mode: PowerShell names ignore case, $Mode is the parameter
    Write-Log "watching ($source), every 5 s"
    $base = if ($NoticeUrl) { $NoticeUrl.TrimEnd('/') } else { 'http://169.254.169.254' }
    $token = $null; $tokenAt = 0; $idle = $false
    while ($true) {
        $notice = $null; $advice = $false
        if ($NoticeFile) {
            if (Test-Path $NoticeFile) { try { $notice = Get-Content $NoticeFile -Raw | ConvertFrom-Json } catch { } }
        } else {
            if (-not $token -or ((Get-Epoch) - $tokenAt) -gt 3600) {
                $t = Invoke-Http 'PUT' "$base/latest/api/token" @{ 'X-aws-ec2-metadata-token-ttl-seconds' = '21600' }
                if ($t.Code -eq 200) { $token = $t.Body; $tokenAt = Get-Epoch; if ($idle) { Write-Log 'metadata service is back'; $idle = $false } }
                elseif ($t.Code -eq 0 -or $t.Code -ge 500) {
                    if (-not $idle) { Write-Log 'no metadata service here: idling, retry every 60 s'; $idle = $true }
                    Start-Sleep 60; continue
                } else { $token = 'none'; $tokenAt = Get-Epoch }
            }
            $h = if ($token -and $token -ne 'none') { @{ 'X-aws-ec2-metadata-token' = $token } } else { @{} }
            $a = Invoke-Http 'GET' "$base/latest/meta-data/spot/instance-action" $h
            if ($a.Code -eq 200) { try { $notice = $a.Body | ConvertFrom-Json } catch { } }
            elseif ($a.Code -eq 401) { $token = $null }
            elseif ($a.Code -eq 0) { $token = $null; Start-Sleep 60; continue }
            if (-not $notice) {
                $b = Invoke-Http 'GET' "$base/latest/meta-data/events/recommendations/rebalance" $h
                if ($b.Code -eq 200) { $advice = $true; $bn = $null; try { $bn = $b.Body | ConvertFrom-Json } catch { } }
            }
        }
        if ($notice -and $notice.action) { Invoke-Takeback $notice 'notice'; return }
        if ($advice) {
            $p = Get-NoteObj
            if (-not $p) {
                Save-Json $NoteF ([ordered]@{ state = 'warning'; action = 'rebalance'; aws_time = [string]$bn.noticeTime; noticed_at = (Get-Date -Format 'o'); noticed_epoch = (Get-Epoch); machine = $env:COMPUTERNAME; saved = $null })
                Write-Log 'rebalance recommendation: noted, nothing stopped'
            }
        }
        Start-Sleep 5
    }
}

# ---------------------------------------------------------------------------------------------- install, remove, status
function Install-Watch {
    New-Item -ItemType Directory -Force -Path $Dir | Out-Null
    if ($PSCommandPath -ne "$Dir\spot_watch.ps1") { [IO.File]::WriteAllText("$Dir\spot_watch.ps1", $Own, [Text.Encoding]::ASCII) }  # sent as a script block; a file already is in place
    $arg = "-NoProfile -ExecutionPolicy Bypass -File `"$Dir\spot_watch.ps1`" -Mode watch -Root `"$Root`" -Games `"$Games`" -Tag `"$Tag`""
    if ($NoticeFile) { $arg += " -NoticeFile `"$NoticeFile`"" }
    if ($NoticeUrl) { $arg += " -NoticeUrl `"$NoticeUrl`"" }
    Remove-Item "$Dir\stop-request" -Force -ErrorAction SilentlyContinue
    $a = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $arg
    $t = New-ScheduledTaskTrigger -AtStartup
    $p = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
    $s = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -MultipleInstances IgnoreNew -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
    Register-ScheduledTask -TaskName $Task -Action $a -Trigger $t -Principal $p -Settings $s -Force | Out-Null
    Start-ScheduledTask -TaskName $Task
    Write-Status
}
function Remove-Watch {
    Stop-Watcher
    Unregister-ScheduledTask -TaskName $Task -Confirm:$false -ErrorAction SilentlyContinue
    Write-Status
}
function Stop-Watcher {
    Stop-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue
    $f = "$Dir\watch.pid"
    if (Test-Path $f) {
        $id = [int](Get-Content $f -Raw)
        $p = Get-CimInstance Win32_Process -Filter "ProcessId=$id" -ErrorAction SilentlyContinue
        if ($p -and $p.CommandLine -like '*spot_watch.ps1*') { & taskkill.exe /PID $id /T /F 2>&1 | Out-Null }
        Remove-Item $f -Force -ErrorAction SilentlyContinue
    }
}
function Write-Status {
    $on = [bool](Get-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue)
    "SPOT $(if ($on) { 'on' } else { 'off' })"
    $alive = $false
    if (Test-Path "$Dir\watch.pid") { $alive = [bool](Get-Process -Id ([int](Get-Content "$Dir\watch.pid" -Raw)) -ErrorAction SilentlyContinue) }
    "SPOTPROC $(if ($alive) { 'yes' } else { 'no' })"
    $n = Get-NoteObj
    if ($n) { "SPOTNOTE " + ($n | ConvertTo-Json -Depth 8 -Compress) }
}

switch ($Mode) {
    'watch' { Start-Watch }
    'install' { Install-Watch }
    'remove' { Remove-Watch }
    'status' { Write-Status }
}
