@echo off
setlocal
for %%I in ("%~dp0..") do set "ROOT=%%~fI"
if not exist "%ROOT%\backend\.venv\Scripts\activate.bat" (
  echo Backend environment missing. Run scripts\setup_windows.bat first.
  pause
  exit /b 1
)
if not exist "%ROOT%\frontend\node_modules" (
  echo Frontend dependencies missing. Run scripts\setup_windows.bat first.
  pause
  exit /b 1
)
if not exist "%ROOT%\backend\.env" (
  echo backend\.env is missing. Run scripts\setup_windows.bat first.
  pause
  exit /b 1
)

start "ORBIT Backend" cmd /k ""%~dp0backend_windows.bat""
start "ORBIT Frontend" cmd /k ""%~dp0frontend_windows.bat""
timeout /t 4 /nobreak >nul
start "" "http://127.0.0.1:5173"
echo ORBIT started in separate terminal windows.
echo Dashboard: http://127.0.0.1:5173
echo API docs:  http://127.0.0.1:8000/docs
echo Close the two ORBIT terminal windows to stop the local processes.
