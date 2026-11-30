@echo off
for %%I in ("%~dp0..\backend") do cd /d "%%~fI"
if not exist ".venv\Scripts\activate.bat" (
  echo Backend environment missing. Run scripts\setup_windows.bat first.
  pause
  exit /b 1
)
call ".venv\Scripts\activate.bat"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
