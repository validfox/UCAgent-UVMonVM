@echo off
setlocal EnableExtensions
cd /d "%~dp0"

rem Start UCAgent Master; scan ports from 8800 upwards and use the first free one.
set "HOST=127.0.0.1"
set "PORT=8800"
set "PORT_MAX=8950"

:find_port
netstat -ano | findstr /R /C:":%PORT% .*LISTENING" >nul
if not errorlevel 1 goto next_port
goto pick_python

:next_port
set /a PORT+=1
if %PORT% GTR %PORT_MAX% (
  echo [ERROR] No free port between 8800 and %PORT_MAX%.
  exit /b 1
)
goto find_port

:pick_python
rem Pick an interpreter that can import UCAgent's dependencies (langchain_core, fastapi, ...).
set "PY="
if defined UCAGENT_PYTHON if exist "%UCAGENT_PYTHON%" set "PY=%UCAGENT_PYTHON%"
if defined PY goto python_ready

rem 1) python on PATH (only if it has the dependencies)
where python >nul 2>nul
if not errorlevel 1 (
  python -c "import langchain_core, fastapi" >nul 2>nul
  if not errorlevel 1 set "PY=python"
)
if defined PY goto python_ready

rem 2) fallback: TeleAgent bundled Python runtime (has UCAgent deps in this workspace)
set "TELE_PY=%USERPROFILE%\.local\share\TeleAgent\runtimes\python\python.exe"
if exist "%TELE_PY%" (
  "%TELE_PY%" -c "import langchain_core, fastapi" >nul 2>nul
  if not errorlevel 1 set "PY=%TELE_PY%"
)
if defined PY goto python_ready

echo [ERROR] No Python with UCAgent dependencies was found.
echo   Options:
echo     1) set UCAGENT_PYTHON=C:\path\to\python.exe  (an env with UCAgent deps)
echo     2) or install deps: python -m pip install langchain-core fastapi aiohttp ...
echo     3) or see the TeleAgent bundled runtime: %TELE_PY%
pause
exit /b 1

:python_ready
rem Locate git for GitPython (PATH may be broken/missing git even if Git for Windows is installed).
set "GIT_EXE="
where git >nul 2>nul
if not errorlevel 1 set "GIT_EXE=git"
if not defined GIT_EXE if exist "%ProgramFiles%\Git\cmd\git.exe" set "GIT_EXE=%ProgramFiles%\Git\cmd\git.exe"
if not defined GIT_EXE if exist "%ProgramFiles%\Git\bin\git.exe" set "GIT_EXE=%ProgramFiles%\Git\bin\git.exe"
if not defined GIT_EXE if exist "%ProgramFiles(x86)%\Git\cmd\git.exe" set "GIT_EXE=%ProgramFiles(x86)%\Git\cmd\git.exe"
if not defined GIT_EXE if exist "%LOCALAPPDATA%\Programs\Git\cmd\git.exe" set "GIT_EXE=%LOCALAPPDATA%\Programs\Git\cmd\git.exe"
if defined GIT_EXE (
  set "GIT_PYTHON_GIT_EXECUTABLE=%GIT_EXE%"
  for %%D in ("%GIT_EXE%") do set "PATH=%%~dpD;%PATH%"
) else (
  echo [WARN] git was not found; GitPython may fail. Install Git for Windows or set GIT_PYTHON_GIT_EXECUTABLE.
)

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

echo ============================================================
echo  UCAgent Master is starting
echo    Python: %PY%
if defined GIT_EXE echo    Git:    %GIT_EXE%
echo    URL:    http://%HOST%:%PORT%/
echo    Remote: http://%HOST%:%PORT%/remote/
echo ============================================================

if /i "%~1"=="--no-open" goto skip_open
start "" /b powershell -NoProfile -WindowStyle Hidden -Command "Start-Sleep -Seconds 12; Start-Process 'http://%HOST%:%PORT%/remote/'"
:skip_open

"%PY%" -m ucagent --as-master-persist --as-master %HOST%:%PORT%
echo.
echo UCAgent Master exited (code %ERRORLEVEL%).
pause
