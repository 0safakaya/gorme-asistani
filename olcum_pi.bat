@echo off
chcp 65001 >nul
cd /d "%~dp0"
set KAMERA=http://gorme.local:8000/stream.mjpg
venv\Scripts\python.exe measure.py chair 0.80
pause
