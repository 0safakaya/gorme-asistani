@echo off
chcp 65001 >nul
cd /d "%~dp0"
set KAMERA=
echo Laptop kamerasi ile baslatiliyor (yedek)...
venv\Scripts\python.exe main.py
pause
