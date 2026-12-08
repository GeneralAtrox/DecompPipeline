@echo off
setlocal EnableExtensions DisableDelayedExpansion
rem Toy Commander native port: double-click to play laptop2's newest work, built here. It asks laptop2 (a few seconds at most)
rem for the newest source, copies what changed, builds what changed on this laptop (progress shown; the first build takes
rem a while, later ones only the changed files), prints which commit it built, and starts the game. It may crash: it is
rem the newest, not a checked build. A failed build shows its error and stops: nothing older is started in its place.
rem With laptop2 off it builds the source already here. Your repositories are never touched: the source is kept in
rem ..\play\src\ToyCommander (and the build kit beside it). Saves and settings are in ..\play\ToyCommander\data, shared with
rem "Play Published Build.bat"; the log is ..\play\ToyCommander\data\logs\port.log. The shared script is ..\play\launch.py.
rem "Play Published Build.bat" plays laptop2's last published (checked) build at once, with nothing built; "Build and Play (this
rem laptop).bat" builds this repository's own copy instead.
rem Extra arguments go to port.exe, e.g.  "Start Game.bat" --window full
python "%~dp0..\play\launch.py" ToyCommander "%~dp0Toy Commander\Toy Commander (Europe) (En,Fr,De,Es).cue" --live %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    echo.
    echo Toy Commander stopped with code %RC%. The messages above say why; once the game has started, its log is play\ToyCommander\data\logs\port.log.
    pause
)
exit /b %RC%
