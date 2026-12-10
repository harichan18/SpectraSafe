@echo off
title SpectraSafe - Cloud MQTT Receiver & Live Dashboard
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Python environment not found at .venv\Scripts\python.exe
    pause
    exit /b 1
)

echo Starting SpectraSafe (EMQX Cloud Receiver + Live Dashboard)...
echo Opening http://127.0.0.1:5000 in your browser...
start "" http://127.0.0.1:5000
".venv\Scripts\python.exe" -m python.run_system
pause
