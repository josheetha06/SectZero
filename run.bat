@echo off
REM SectorZero - one-click start (Windows)
cd /d "%~dp0"
if not exist .venv (
  echo Setting up for the first time...
  py -m venv .venv || python -m venv .venv
  .venv\Scripts\python -m pip install -q -r requirements.txt
)
REM Optional: set your Anthropic API key to enable the Claude-powered mentor
REM set ANTHROPIC_API_KEY=sk-ant-...
start "" http://127.0.0.1:8000
.venv\Scripts\python -m uvicorn main:app --app-dir backend --port 8000
