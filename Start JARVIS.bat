@echo off
cd /d "%~dp0"
title J.A.R.V.I.S.
if not exist ".venv\Scripts\python.exe" (
  echo Run "Setup JARVIS" first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m jarvis voice
rem 2 = JARVIS is already running: nothing to fix, so no pause
if %errorlevel%==2 exit /b 0
if errorlevel 1 pause
