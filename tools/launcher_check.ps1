# MAIN_LAPTOP_OK=launcher-check: one hidden, headless run of the game the launcher starts; own PIDs only.
# The launcher check, one script for every game and card. The output folder is an argument with no default, so a card can't
# write into another card's folder by copying a script (the U095 and gold-capitals cards' runs both wrote to .work\u117\lcheck).
# usage: pwsh -File tools\launcher_check.ps1 -Game "<game root with Start Game.bat>" -Out "<game>\.work\<card>\lcheck" [-StopAt 11100] [-DumpFrame 11000]
# Prints the game's key log lines and each dumped frame's short hash. Clears the files in -Out first (only -Out, only files).
# Two kinds of Start Game.bat:
#  - one that starts game.exe itself (Dragon Force): it is run hidden with the check's arguments.
#  - one that runs play\launch.py GAME DISC --live (Toy Commander, Power Stone 2, Spawn: port.exe; Robo Pit: robopit.exe).
#    The bat is not run: its --live path asks laptop2 for newer source and rebuilds. The exe that path last built
#    (play\src\GAME\port\build\x86\port.exe, or play\src\GAME\port\build\<name>.exe for a Saturn game) is started on the
#    bat's disc with launch.py's own arguments plus the check's, and --data-directory/--save-dir in -Out, so the user's
#    saves and settings (play\GAME\data) are neither read nor written. Nothing is synced or built.
# Nearest existing: the per-card copies of Dragon Force's .work\<card>\lcheck.ps1, and play\launch.py live() / saturn_local.py live().
param(
    [Parameter(Mandatory = $true)][string]$Game,
    [Parameter(Mandatory = $true)][string]$Out,
    [int]$StopAt = 11100,
    [int]$DumpFrame = 11000
)
$G = $Game.TrimEnd('\'); $O = $Out
$bat = "$G\Start Game.bat"
if (-not (Test-Path $bat)) { "no Start Game.bat in $G"; exit 2 }
New-Item -ItemType Directory -Force $O | Out-Null
Get-ChildItem $O -File -EA SilentlyContinue | Remove-Item -Force
$a = @('--headless', '--fixed-clock', '1', '--present', 'tick', '--stop-at', $StopAt, '--dump-frames', $DumpFrame, '--dump-dir', "`"$O`"", '--log', "`"$O\port.log`"")
$line = Get-Content $bat | Where-Object { $_ -match 'launch\.py' -and $_ -notmatch '^\s*rem\b' } | Select-Object -First 1
$t0 = Get-Date
if ($line) {
    $q = [regex]::Matches($line, '"([^"]*)"') | ForEach-Object { $_.Groups[1].Value -replace '%~dp0', "$G\" }
    $launch = $q | Where-Object { $_ -match 'launch\.py$' } | Select-Object -First 1
    $disc = $q | Where-Object { $_ -match '\.(cue|gdi|iso|chd)$' } | Select-Object -First 1
    $name = if ($line -match 'launch\.py"?\s+(\S+)\s') { $Matches[1] } else { $null }
    if (-not $launch -or -not $disc -or -not $name) { "cannot read launch.py, game or disc from: $line"; exit 2 }
    $src = Join-Path (Split-Path ([IO.Path]::GetFullPath($launch))) "src\$name\port\build"
    $exe = Get-Item "$src\x86\port.exe" -EA SilentlyContinue
    if (-not $exe) { $exe = Get-ChildItem $src -Filter *.exe -File -EA SilentlyContinue | Select-Object -First 1 }
    if (-not $exe) { "no build of $name in $src yet: start the game once with Start Game.bat (it builds), then check again"; exit 1 }
    if (-not (Test-Path $disc)) { "no disc at $disc"; exit 2 }
    "build: $($exe.FullName) ($($exe.LastWriteTime.ToString('yyyy-MM-dd HH:mm')))"
    $a = @('--disc', "`"$disc`"", '--seconds', '86400', '--data-directory', "`"$O\data`"", '--save-dir', "`"$O\data\saves`"") + $a
    if ($exe.Name -ne 'port.exe') { $a += @('--frames', $StopAt) }  # the Saturn exe stops on --frames, not --stop-at
    $p = Start-Process -FilePath $exe.FullName -ArgumentList ($a -join ' ') -WindowStyle Hidden -PassThru -WorkingDirectory $exe.DirectoryName
    "$($exe.Name) pid $($p.Id)"
    if (-not $p.WaitForExit(150000)) { "timeout"; taskkill /PID $p.Id /T /F | Out-Null }
    "seconds $([int]((Get-Date)-$t0).TotalSeconds)"
} else {
    # stdin from NUL: a "pause" in the bat after a failed run ends at once instead of waiting
    $c = Start-Process -FilePath cmd.exe -ArgumentList "/c `"`"$bat`" $($a -join ' ') <NUL`"" -WindowStyle Hidden -PassThru -WorkingDirectory $G
    "cmd pid $($c.Id)"
    $g = $null
    while (-not $g -and ((Get-Date) - $t0).TotalSeconds -lt 20) { Start-Sleep -Milliseconds 300; $g = Get-CimInstance Win32_Process -Filter "ParentProcessId=$($c.Id) and Name='game.exe'" }
    if (-not $g) { $k = Get-CimInstance Win32_Process -Filter "ParentProcessId=$($c.Id)"; foreach ($x in $k) { $g = Get-CimInstance Win32_Process -Filter "ParentProcessId=$($x.ProcessId) and Name='game.exe'"; if ($g) { break } } }
    if (-not $g) { "no game.exe child"; taskkill /PID $c.Id /T /F | Out-Null; exit 1 }
    "game.exe pid $($g.ProcessId): $($g.CommandLine.Substring(0,[Math]::Min(200,$g.CommandLine.Length)))"
    $p = Get-Process -Id $g.ProcessId
    if (-not $p.WaitForExit(150000)) { "timeout"; taskkill /PID $g.ProcessId /T /F | Out-Null }
    "seconds $([int]((Get-Date)-$t0).TotalSeconds)"
    if (-not $c.WaitForExit(15000)) { "Start Game.bat still running: stopped"; taskkill /PID $c.Id /T /F | Out-Null }
}
Select-String -Path "$O\port.log" -Pattern 'headless|mouse:|dragons:|auto-resolve:|markers:|dialogue: Quick|cartridge|exit:|STUB #|crash|dispatch:|usage:' -EA SilentlyContinue | Select -First 10 | % { $_.Line.Substring(0,[Math]::Min(170,$_.Line.Length)) }
Get-ChildItem $O -Filter *.png | % { $_.Name + ' ' + (Get-FileHash $_.FullName).Hash.Substring(0,10).ToLower() }
