@echo off
cd /d %~dp0
python -m pip install -r requirements.txt
start "" http://localhost:8080
python run.py
pause
