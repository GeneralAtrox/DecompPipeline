@echo off
rem Robo Pit: builds this folder's newest source with DecompPipeline's Saturn kit (the first build translates the code and
rem takes several minutes; later ones build only what changed), prints what it built, and starts it. A failed build shows
rem the error and stops; no older build is started in its place. Nothing in this folder is written: the build is in
rem C:\Projects\DreamCast\play\src\Robopit. The game's own window opens; arguments are passed to the game.
python "C:\Projects\DreamCast\play\launch.py" Robopit "%~dp0Robo Pit (Europe)\Robo Pit (Europe)\Robo Pit (Europe).cue" --live %*
if errorlevel 1 pause
