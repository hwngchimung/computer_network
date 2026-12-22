@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYEXE="
for /f "delims=" %%P in ('where.exe python.exe 2^>nul ^| findstr /i /v "Microsoft\\WindowsApps"') do if not defined PYEXE set "PYEXE=%%P"
if not defined PYEXE (
  for /f "delims=" %%P in ('where.exe node.exe 2^>nul') do if exist "%%~dpP..\..\python\python.exe" set "PYEXE=%%~dpP..\..\python\python.exe"
)
if not defined PYEXE (
  for /d %%P in ("%ProgramFiles%\WindowsApps\OpenAI.CodexPrimaryRuntime.*") do if exist "%%~fP\dependencies\python\python.exe" set "PYEXE=%%~fP\dependencies\python\python.exe"
)
if not defined PYEXE if exist "%ProgramFiles%\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1130-87-0_26.1130.87.0_x64__3k8sg7r9htsxt\dependencies\python\python.exe" set "PYEXE=%ProgramFiles%\WindowsApps\OpenAI.CodexPrimaryRuntime.v26-1130-87-0_26.1130.87.0_x64__3k8sg7r9htsxt\dependencies\python\python.exe"
if not defined PYEXE set "PYEXE=py.exe"
"%PYEXE%" -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>nul
if errorlevel 1 (
  echo Install Python 3.10+ or open XEM-LAI.html for offline replay.
  pause
  exit /b 1
)
if /i "%~1"=="test" goto test
if /i "%~1"=="bench" goto bench
if /i "%~1"=="auto" goto auto
"%PYEXE%" demo.py --step --origin-port 0 --proxy-port 0
pause
exit /b
:auto
"%PYEXE%" demo.py --origin-port 0 --proxy-port 0
exit /b
:bench
"%PYEXE%" benchmark.py
exit /b
:test
"%PYEXE%" -m unittest -v test_proxy
exit /b
