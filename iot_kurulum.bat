@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === 1/3 Laptop: MQTT ve panel kutuphaneleri kuruluyor ===
venv\Scripts\python.exe -m pip install paho-mqtt flask
if errorlevel 1 goto hata
echo.
echo === 2/3 Laptop: yeni uyari sesleri uretiliyor ===
venv\Scripts\python.exe pregenerate.py
echo.
echo === 3/3 Pi: dosyalar gonderiliyor ve MQTT + IoT servisi kuruluyor ===
echo (Pi acik ve hotspot'a bagli olmali. Pi'nin parolasi bir kez sorulacak.)
scp pi\pi_iot.py pi\gorme-iot.service pi\mosquitto-gorme.conf pi\pi_kurulum.sh kaya@gorme.local:~/
if errorlevel 1 goto hata
ssh -t kaya@gorme.local "bash ~/pi_kurulum.sh"
if errorlevel 1 goto hata
echo.
echo KURULUM TAMAM.
pause
goto :eof
:hata
echo.
echo Bir adimda hata oldu. Bu pencerenin ekran goruntusunu gonder.
pause
