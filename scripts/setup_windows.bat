@echo off
setlocal
for %%I in ("%~dp0..") do set "ROOT=%%~fI"
cd /d "%ROOT%"

where py >nul 2>&1
if errorlevel 1 (
  echo ERROR: Python launcher not found. Install Python 3.11 and enable the py launcher.
  exit /b 1
)
py -3.11 --version
if errorlevel 1 (
  echo ERROR: Python 3.11 is required for the documented Windows setup.
  exit /b 1
)

where node >nul 2>&1
if errorlevel 1 (
  echo ERROR: Node.js is not installed. Install Node.js 20 or newer.
  exit /b 1
)
where npm >nul 2>&1
if errorlevel 1 (
  echo ERROR: npm is not available. Repair the Node.js installation.
  exit /b 1
)

if not exist "backend\.venv\Scripts\python.exe" (
  echo Creating backend virtual environment...
  py -3.11 -m venv backend\.venv
  if errorlevel 1 exit /b 1
)

echo Installing backend dependencies...
call "backend\.venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 exit /b 1
call "backend\.venv\Scripts\python.exe" -m pip install -r "backend\requirements.txt"
if errorlevel 1 exit /b 1

if not exist "backend\.env" (
  copy "backend\.env.example" "backend\.env" >nul
  echo Created backend\.env from the example. Add your Gemini API key before enabling AI research.
) else (
  echo Existing backend\.env preserved.
)

echo Installing frontend dependencies...
pushd "frontend"
call npm install
if errorlevel 1 (
  popd
  exit /b 1
)
popd

echo.
echo Setup complete. Review backend\.env, then run scripts\start_windows.bat.
echo Live exchange orders are disabled in this build; this launcher uses loopback only.
exit /b 0
