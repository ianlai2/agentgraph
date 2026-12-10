@echo off
rem Starts agentgraph (workers + phone console + notifications) on this PC.
rem First run creates a virtual environment and installs the package.
cd /d "%~dp0.."
if not exist .venv (
  py -3 -m venv .venv 2>nul || python -m venv .venv
  if errorlevel 1 ( echo Python 3.11+ is required: https://www.python.org/downloads/ & pause & exit /b 1 )
)
call .venv\Scripts\activate.bat
python -m pip install --quiet --upgrade pip
python -m pip install --quiet -e .
if not exist agentgraph.env copy deploy\agentgraph.env.example agentgraph.env >nul
python -m agentgraph.serve
pause
