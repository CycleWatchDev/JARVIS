@echo off
cd /d "%~dp0"
title J.A.R.V.I.S.
if not exist ".venv\Scripts\python.exe" (
  echo Run "Setup JARVIS" first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m jarvis voice
if errorlevel 1 pause
