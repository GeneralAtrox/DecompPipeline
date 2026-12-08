# Opt-in idle shutdown for a rented server (machine_setup.py --idle-stop N installs it as a scheduled task that runs this every
# 5 minutes as SYSTEM). It shuts the machine down only when ALL hold for N consecutive minutes: no kit job (python, java, cl,
# ninja or cmake whose command line is under the kit or games folder, and no running jobreg job), no setup install job, no ssh
# or RDP session, the machine up for at least N minutes, and CPU under 10 percent. State: last-busy time in one small json file;
# log: one line per decision, capped at 1 MB. -WhatIf prints the decision and never shuts down or saves state.
# Lives in <system drive>\Projects\DecompPipeline\.work\idle-stop (a sibling of the .work\gm checkout, which a kit sync replaces).
# ASCII only. Nearest existing: none on the machine (the kit has no idle shutdown); the task is made by machine_setup.ps1.
# Every path is absolute: a SYSTEM scheduled task starts in the Windows System32 folder, so a relative path or an unset variable would write there.
# The root comes from this script's own place (<Root>\.work\idle-stop\idle_stop.ps1); the system drive is taken from the Windows folder.
param([int]$Minutes = 20, [switch]$WhatIf)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Continue'
$Drive = [IO.Path]::GetPathRoot($env:windir).TrimEnd('\')
$Root = "$Drive\Projects\DecompPipeline"
if ($PSScriptRoot -match '^(?<r>[A-Za-z]:[\\].+)[\\][.]work[\\]idle-stop$') { $Root = $Matches['r'] }
if ($Root -notmatch '^[A-Za-z]:[\\]' -or $Root -like "$env:windir*") { throw "idle_stop: refusing a root that is not absolute or is under Windows: '$Root'" }
$Dir = "$Root\.work\idle-stop"
$State = "$Dir\state.json"
$Log = "$Dir\idle-stop.log"
$Now = Get-Date
$why = New-Object System.Collections.ArrayList

# kit jobs: a worker process whose command line is under the kit or the games folder
$under = @("*$Drive\Projects\DecompPipeline*", "*$Drive/Projects/DecompPipeline*", "*$Drive\Projects\Phangrade\Integrations*", "*$Drive/Projects/Phangrade/Integrations*")
$names = 'python.exe', 'pythonw.exe', 'py.exe', 'java.exe', 'cl.exe', 'link.exe', 'ninja.exe', 'cmake.exe'
$procs = Get-CimInstance Win32_Process | Where-Object { $names -contains $_.Name -and $_.CommandLine -and $_.ProcessId -ne $PID }
$jobs = @($procs | Where-Object { $c = $_.CommandLine; @($under | Where-Object { $c -like $_ }).Count -gt 0 })
if ($jobs.Count) { [void]$why.Add("kit job running ($($jobs.Count) process: $(($jobs | Select-Object -First 3 | ForEach-Object { $_.Name }) -join ','))") }

# jobreg, when the kit checkout has it
$reg = "$Root\.work\gm\tools\jobreg.py"
if (Test-Path $reg) {
    $o = & cmd.exe /c "py -3.12 `"$reg`" list 2>&1" | Out-String
    if ($o -match '(?i)\brunning\b') { [void]$why.Add('jobreg shows a running job') }
}

# the setup's own install job
$pf = "$Root\.work\setup\job.pid"
if ((Test-Path $pf) -and -not (Test-Path "$Root\.work\setup\done.json")) {
    $id = [int](Get-Content $pf -Raw)
    if (Get-Process -Id $id -ErrorAction SilentlyContinue) { [void]$why.Add('setup install job running') }
}

# ssh and RDP sessions
$sshd = @(Get-CimInstance Win32_Process | Where-Object { $_.Name -in 'sshd.exe', 'sshd-session.exe' })
$ids = @($sshd | ForEach-Object { $_.ProcessId })
$sessions = @($sshd | Where-Object { $_.Name -eq 'sshd-session.exe' -or $ids -contains $_.ParentProcessId })
if ($sessions.Count) { [void]$why.Add("ssh session connected ($($sessions.Count) sshd processes)") }
$q = ''
if (Get-Command query.exe -ErrorAction SilentlyContinue) { $q = & query.exe user 2>$null | Out-String }
if ($q -match '\sActive\s') { [void]$why.Add('a user is signed in (RDP or console, active)') }

# uptime and CPU
$up = [int]($Now - (Get-CimInstance Win32_OperatingSystem).LastBootUpTime).TotalMinutes
if ($up -lt $Minutes) { [void]$why.Add("up only $up min (needs $Minutes)") }
$cpu = 0
$n = 3
for ($i = 0; $i -lt $n; $i++) {
    $cpu += (Get-CimInstance Win32_PerfFormattedData_PerfOS_Processor -Filter "Name='_Total'").PercentProcessorTime
    if ($i -lt $n - 1) { Start-Sleep 1 }
}
$cpu = [int]($cpu / $n)
if ($cpu -ge 10) { [void]$why.Add("CPU at $cpu percent (needs under 10)") }

# decision
$last = $Now
if (Test-Path $State) { try { $last = [datetime](Get-Content $State -Raw | ConvertFrom-Json).last_busy } catch { $last = $Now } }
if ($why.Count) { $last = $Now; $line = 'busy: ' + ($why -join '; ') }
else {
    $idle = [int]($Now - $last).TotalMinutes
    if ($idle -ge $Minutes) { $line = "IDLE for $idle min (limit $Minutes): shutting down" } else { $line = "idle for $idle of $Minutes min, not yet" }
}
if ($WhatIf) {
    "DECISION (dry run) $line"
    if ($line -clike 'IDLE*') { 'WOULD SHUT DOWN (dry run: nothing done)' }
    return
}
New-Item -ItemType Directory -Force -Path $Dir | Out-Null
[IO.File]::WriteAllText($State, (@{ last_busy = $last.ToString('o') } | ConvertTo-Json -Compress), (New-Object Text.UTF8Encoding $false))
if ((Test-Path $Log) -and (Get-Item $Log).Length -gt 1MB) { $keep = Get-Content $Log -Tail 500; Set-Content $Log $keep -Encoding ASCII }
Add-Content -Path $Log -Value ("{0} {1}" -f $Now.ToString('yyyy-MM-dd HH:mm:ss'), $line) -Encoding ASCII
if ($line -clike 'IDLE*') { & shutdown.exe /s /t 120 /c "Idle: no Game Monitor work for $Minutes minutes" }
