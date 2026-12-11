@echo off
setlocal
cd /d "%~dp0"
title JARVIS setup
set "JARVIS_AUTO=1"
if not exist "%~dp0requirements.txt" (
  echo.
  echo  JARVIS needs to be unzipped first.
  echo  Close this window, right-click jarvis-school.zip, choose "Extract All", click Extract,
  echo  then open the new jarvis-school folder and double-click "Setup JARVIS" there.
  echo.
  pause
  exit /b 1
)
echo.
echo  ===============================
echo        J.A.R.V.I.S.  -  setup
echo  ===============================
echo.

set "PYEXE="
set "PYARGS="
where py >nul 2>nul && py -3.12 -c "import sys" >nul 2>nul && (set "PYEXE=py" & set "PYARGS=-3.12")
if not defined PYEXE where py >nul 2>nul && py -3 -c "import sys; assert sys.version_info>=(3,10)" >nul 2>nul && (set "PYEXE=py" & set "PYARGS=-3")
if not defined PYEXE if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PYEXE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PYEXE (
  echo  Installing Python 3.12 ^(one time^)...
  winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
  set "PYEXE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
)
if not exist ".venv\Scripts\python.exe" (
  echo  Creating JARVIS's Python environment...
  "%PYEXE%" %PYARGS% -m venv .venv
  if errorlevel 1 goto :fail
)
set "VPY=.venv\Scripts\python.exe"
rem uv installs packages many times faster than pip; its downloads stay in %USERPROFILE%\.jarvis\uv
set "UV_CACHE_DIR=%USERPROFILE%\.jarvis\uv\cache"
set "UV_LINK_MODE=copy"
set "UVX=.venv\Scripts\uv.exe"
echo  Installing JARVIS ^(a minute or two the first time^)...
"%VPY%" -m pip install --upgrade pip uv -q
call :install requirements.txt
if errorlevel 1 goto :fail
echo  Installing voice and camera features...
call :install requirements-voice.txt || echo  Voice didn't install; you can still type to JARVIS.
if "%JARVIS_SETUP_INSTALL_ONLY%"=="1" (
  echo  Installed.
  exit /b 0
)
echo  Preparing desktop control ^(downloads once^)...
"%VPY%" -m jarvis desktop install || echo  Desktop control didn't set up; run "python -m jarvis desktop install" later.

"%VPY%" -m jarvis setup
echo.
echo  Starting JARVIS...
start "" "%~dp0Start JARVIS.bat"
timeout /t 15
exit /b 0

:install
rem uv first; plain pip if uv can't
if exist "%UVX%" "%UVX%" pip install --python "%VPY%" -q -r %1 && exit /b 0
"%VPY%" -m pip install -q -r %1
exit /b %errorlevel%

:fail
echo.
echo  Something went wrong above. Take a screenshot of this window and send it to Claude.
pause
exit /b 1
