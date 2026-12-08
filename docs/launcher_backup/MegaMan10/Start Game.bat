@echo off
cd /d "%~dp0"
if not exist xbox_run.exe (echo xbox_run.exe is not here: run Build.bat first. & pause & exit /b 1)
set "XB_GAME_DIR=%~dp0game\data"
set "XB_SAVE_DIR=%~dp0save"
if not exist save mkdir save
start "" xbox_run.exe --image "%~dp0game\image.bin" --entry 821b9b58 --log "%~dp0run.log" --seconds 0
