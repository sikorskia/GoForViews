@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Brak srodowiska Python. Sprawdz instalacje w README.md.
  pause
  exit /b 1
)
echo Widoki - http://127.0.0.1:8765
echo Aby zatrzymac serwer, nacisnij Ctrl+C w tym oknie.
".venv\Scripts\python.exe" -X utf8 app.py
if errorlevel 1 pause
