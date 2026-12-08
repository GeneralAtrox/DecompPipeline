@echo off
rem Starts the Game Monitor helper and opens it in your browser. Close this window to stop it.
rem Nearest existing: the games' Start Game.bat files - they start a game; this starts the monitor.
cd /d "%~dp0app"
py -3.12 server.py
rem A newer start closes this copy by itself: the window then closes too. It stays open only after an error.
if errorlevel 1 pause
