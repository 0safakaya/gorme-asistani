@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Pi'deki programlar ve modeller guncelleniyor...
scp pi\pi_main.py kaya@gorme.local:~/yz/
if errorlevel 1 goto hata
scp pi\modeller\yolo26n.onnx pi\modeller\best.onnx pi\modeller\best_3sinif.onnx kaya@gorme.local:~/yz/modeller/
if errorlevel 1 goto hata
scp pi\pi_iot.py kaya@gorme.local:~/
if errorlevel 1 goto hata
ssh kaya@gorme.local "sudo systemctl stop gorme-ai; sudo systemctl start gorme-kamera"
echo IoT servisi yeniden baslatiliyor (Pi'nin parolasi sorulabilir)...
ssh -t kaya@gorme.local "sudo systemctl restart gorme-iot"
if errorlevel 1 goto hata
echo Tamam. Gomulu mod icin panelden "Gomulu mod (Pi)" dugmesine basabilirsin.
pause
goto :eof
:hata
echo Hata oldu. Bu pencerenin ekran goruntusunu gonder.
pause
