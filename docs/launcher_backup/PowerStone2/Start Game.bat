@echo off
setlocal EnableExtensions DisableDelayedExpansion
rem Power Stone 2 native port: double-click to play laptop2's newest work, built here. It asks laptop2 (a few seconds at most)
rem for the newest source, copies what changed, builds what changed on this laptop (progress shown; the first build takes
rem a while, later ones only the changed files), prints which commit it built, and starts the game. It may crash: it is
rem the newest, not a checked build. A failed build shows its error and stops: nothing older is started in its place.
rem With laptop2 off it builds the source already here. Your repositories are never touched: the source is kept in
rem ..\play\src\PowerStone2 (and the build kit beside it). Saves and settings are in ..\play\PowerStone2\data, shared with
rem "Play Published Build.bat"; the log is ..\play\PowerStone2\data\logs\port.log. The shared script is ..\play\launch.py.
rem Extra arguments go to port.exe, e.g.  "Start Game.bat" --window full
python "%~dp0..\play\launch.py" PowerStone2 "%~dp0Power Stone 2 (Europe)\Power Stone 2 (Europe)\Power Stone 2 (Europe).cue" --live %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    echo.
    echo Power Stone 2 stopped with code %RC%. The messages above say why; once the game has started, its log is play\PowerStone2\data\logs\port.log.
    pause
)
exit /b %RC%
