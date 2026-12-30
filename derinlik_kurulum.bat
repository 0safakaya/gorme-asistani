@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === Derinlik (taninmayan engel) kurulumu basliyor ===
call venv\Scripts\activate.bat
echo.
echo [1/3] transformers kutuphanesi kuruluyor...
python -m pip install transformers
echo.
echo [2/3] Derinlik modeli indiriliyor (~100 MB, internet gerekli)...
python -c "import derinlik; from transformers import AutoModelForDepthEstimation as M; M.from_pretrained(derinlik.DERINLIK_MODEL); print('MODEL TAMAM')"
echo.
echo [3/3] Yeni uyari cumlesi seslendiriliyor...
python pregenerate.py --hizli
echo.
echo === Bitti. "MODEL TAMAM" yazisini gorduyseniz kurulum basarili. ===
pause
