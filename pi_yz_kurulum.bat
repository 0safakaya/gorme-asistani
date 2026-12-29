@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === Gomulu mod kurulumu: dosyalar Pi'ye gonderiliyor ===
echo (Pi acik ve hotspot'a bagli olmali.)
ssh kaya@gorme.local "mkdir -p ~/yz && rm -rf ~/yz/modeller ~/yz/ses_onbellek"
if errorlevel 1 goto hata
scp pi\pi_main.py pi\gorme-ai.service pi\pi_yz_kurulum.sh kaya@gorme.local:~/yz/
if errorlevel 1 goto hata
echo Modeller gonderiliyor (yaklasik 32 MB)...
scp -r pi\modeller kaya@gorme.local:~/yz/
if errorlevel 1 goto hata
echo Sesler gonderiliyor (451 dosya)...
scp -q -r ses_onbellek kaya@gorme.local:~/yz/
if errorlevel 1 goto hata
echo.
echo === Pi'de kurulum (Pi'nin parolasi bir kez sorulacak) ===
ssh -t kaya@gorme.local "bash ~/yz/pi_yz_kurulum.sh"
if errorlevel 1 goto hata
echo.
echo KURULUM TAMAM.
pause
goto :eof
:hata
echo.
echo Bir adimda hata oldu. Bu pencerenin ekran goruntusunu gonder.
pause
