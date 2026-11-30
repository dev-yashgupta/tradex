@echo off
for %%I in ("%~dp0..\frontend") do cd /d "%%~fI"
if not exist "node_modules" (
  echo Frontend dependencies missing. Run scripts\setup_windows.bat first.
  pause
  exit /b 1
)
call npm run dev -- --host 127.0.0.1
