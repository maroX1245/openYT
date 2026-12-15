@echo off
REM Run TubeDesk from source (dev mode)
cd /d "%~dp0"
if not exist ".venv" (
  python -m venv .venv
  call ".venv\Scripts\activate.bat"
  pip install -q -r requirements.txt
) else (
  call ".venv\Scripts\activate.bat"
)
python main.py
