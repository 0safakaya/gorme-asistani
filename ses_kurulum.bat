@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === Ses kurulumu basliyor ===
call venv\Scripts\activate.bat
echo.
echo [1/2] Kutuphaneler kuruluyor (edge-tts, pygame)...
python -m pip install edge-tts pygame
echo.
echo [2/2] Turkce uyari sesleri uretiliyor (internet gerekli, birkac dakika surer)...
python pregenerate.py > ses_kurulum_log.txt 2>&1
type ses_kurulum_log.txt
echo.
echo === Bitti. Bu pencereyi kapatabilirsiniz. ===
pause
