@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  py -m venv .venv
  if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -c "import flask_sqlalchemy, requests, dotenv, tzdata, langdetect" >nul 2>&1
if errorlevel 1 (
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -m flask --app app init-db
if errorlevel 1 goto failed
echo Olivias Reading Journal: http://127.0.0.1:5001
".venv\Scripts\python.exe" -m flask --app app run --host 127.0.0.1 --port 5001
if errorlevel 1 goto failed
exit /b
:failed
echo Start fehlgeschlagen. Pruefe Python und die Hinweise in README.md.
pause
exit /b 1
