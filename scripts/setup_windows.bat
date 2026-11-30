@echo off
setlocal
for %%I in ("%~dp0..") do set "ROOT=%%~fI"
cd /d "%ROOT%"

REM Use python.exe from PATH. The legacy Windows "py" launcher is optional.
where python >nul 2>&1
if errorlevel 1 (
  echo ERROR: python.exe was not found on PATH.
  echo Open a new terminal after installing Python, then check: python --version
  echo If needed, rerun the Python installer and enable "Add python.exe to PATH".
  exit /b 1
)

python --version
python -c "import sys; print('Using Python:', sys.executable); raise SystemExit(0 if sys.version_info >= (3,11) else 1)"
if errorlevel 1 (
  echo ERROR: ORBIT requires Python 3.11 or newer.
  echo Your Python installation is too old or could not be started.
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
  echo Creating backend virtual environment using the Python version found on PATH...
  python -m venv backend\.venv
  if errorlevel 1 exit /b 1
)

call "backend\.venv\Scripts\python.exe" -c "import sys; print('Virtual environment Python:', sys.version); raise SystemExit(0 if sys.version_info >= (3,11) else 1)"
if errorlevel 1 (
  echo ERROR: Existing backend\.venv is not usable with Python 3.11 or newer.
  echo Delete backend\.venv and rerun this setup script.
  exit /b 1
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
