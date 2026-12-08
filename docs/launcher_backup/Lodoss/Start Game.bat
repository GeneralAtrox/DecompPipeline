@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "LODOSS_ROOT=%~dp0"
set "LODOSS_BUILD=%LODOSS_ROOT%build\port"
set "LODOSS_EXE=%LODOSS_ROOT%build\port\port\Release\lodoss_port.exe"

rem CMake/MSBuild checks dependencies and only rebuilds out-of-date outputs.
set "LODOSS_CMAKE=cmake"
where cmake >nul 2>nul
if errorlevel 1 (
    set "LODOSS_CMAKE=%ProgramFiles%\CMake\bin\cmake.exe"
    if not exist "%ProgramFiles%\CMake\bin\cmake.exe" (
        echo CMake could not be found. Install CMake or add it to PATH.
        pause
        exit /b 1
    )
)

if not exist "%LODOSS_BUILD%\CMakeCache.txt" (
    echo The game build has not been configured.
    echo Run scripts\build-port.ps1 from the project folder first.
    pause
    exit /b 1
)

echo Checking for game source changes...
"%LODOSS_CMAKE%" --build "%LODOSS_BUILD%" --config Release --target lodoss_port --parallel 4
if errorlevel 1 (
    echo.
    echo The game could not be built. See the error above.
    echo If Lodoss is already running, close it and run this launcher again.
    pause
    exit /b 1
)

if not exist "%LODOSS_EXE%" (
    echo The build did not produce the expected Lodoss game executable.
    pause
    exit /b 1
)

for /d %%D in ("%LODOSS_ROOT%.tools\vcpkg\packages\*") do call :add_dependency "%%~fD\bin"

rem Wait while a world export rewrites the game data (press S to skip).
powershell -NoProfile -ExecutionPolicy Bypass -File "%LODOSS_ROOT%scripts\wait-for-world-export.ps1"

pushd "%LODOSS_ROOT%" || exit /b 1
"%LODOSS_EXE%" --assets "%LODOSS_ROOT%artifacts\europe" %*
set "LODOSS_EXIT=%ERRORLEVEL%"
popd
if not "%LODOSS_EXIT%"=="0" (
    echo.
    echo Lodoss exited with error code %LODOSS_EXIT%.
    pause
)
exit /b %LODOSS_EXIT%

:add_dependency
if exist "%~1" set "PATH=%~1;%PATH%"
exit /b 0
