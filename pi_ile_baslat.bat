@echo off
chcp 65001 >nul
cd /d "%~dp0"
set KAMERA=http://gorme.local:8000/stream.mjpg
set MQTT_HOST=gorme.local
echo Pi kamerasi bekleniyor (en fazla 3 dakika)...
set /a deneme=0
:bekle
powershell -NoProfile -Command "try { $c = New-Object Net.Sockets.TcpClient; $c.ConnectAsync('gorme.local',8000).Wait(2000) | Out-Null; if ($c.Connected) { exit 0 } else { exit 1 } } catch { exit 1 }"
if %errorlevel%==0 goto hazir
set /a deneme+=1
if %deneme% geq 45 goto olmadi
<nul set /p "=."
timeout /t 2 >nul
goto bekle

:olmadi
echo.
echo Pi'ye ulasilamadi. Kontrol et:
echo  - Telefonda hotspot acik mi?
echo  - Telefonun bagli cihazlar listesinde "gorme" ve laptop var mi?
echo  - Pi'nin kablosunu cikarip tak, 2 dakika bekle ve bu dosyayi tekrar ac.
echo Yedek: laptop_kamera_ile_baslat.bat
pause
goto :eof

:hazir
echo.
echo Pi hazir. Izleme paneli aciliyor: http://localhost:5000
powershell -NoProfile -Command "try { $c = New-Object Net.Sockets.TcpClient; $c.Connect('localhost',5000); exit 0 } catch { exit 1 }"
if errorlevel 1 (
  start "Izleme Paneli" /min venv\Scripts\python.exe panel.py
  timeout /t 3 >nul
)
start "" http://localhost:5000
echo Program aciliyor: %KAMERA%
venv\Scripts\python.exe main.py
if %errorlevel%==3 (
  echo Panelden gomulu moda gecildi. Bu pencere kapanabilir.
  timeout /t 4 >nul
  goto :eof
)
echo.
choice /c EH /m "Pi de kapatilsin mi? (E=evet, H=hayir)"
if errorlevel 2 goto :eof
call "%~dp0pi_kapat.bat" nopause
