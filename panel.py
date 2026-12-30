"""İzleme paneli: MQTT'deki tüm gorme/# mesajlarını dinler ve tarayıcıda gösterir.

Çalıştırma: python panel.py   ->   tarayıcıda http://localhost:5000
- Canlı değerler: Pi çevrimiçi mi, kamera yayını, işlemci sıcaklığı, Wi-Fi sinyali, laptop kare hızı,
  görülen nesneler, söylenen son uyarılar.
- Geçmiş grafikler: en yakın nesne mesafesi, kare hızı, işlemci sıcaklığı (son 5 dakika).
- Komutlar: uyarı modu (normal / yalnız tehlike), tehlike eşiği, Pi LED testi.
"""
import json
import os
import socket
import subprocess
import sys
import threading
import time
from collections import deque

from flask import Flask, jsonify, request

from iot import yeni_istemci, mqtt, MQTT_HOST, MQTT_PORT

GECMIS_SN = 300
app = Flask(__name__)
lock = threading.Lock()
durum = {"broker": False, "pi": "bilinmiyor", "laptop": "bilinmiyor", "kamera": "bilinmiyor", "calisma": "bilinmiyor",
         "telemetri": {}, "veri": {}, "ayarlar": {}}
uyarilar = deque(maxlen=15)
gecmis = deque(maxlen=GECMIS_SN)          # (zaman, en_yakin_m, fps, cpu_c)
_son_kayit = [0.0]
_son = {"en_yakin_m": None, "fps": None, "cpu": None}


def baglandi(c, userdata, flags, rc, *args):
    durum["broker"] = True
    c.subscribe("gorme/#")


def koptu(c, userdata, *args):
    durum["broker"] = False


son_kare = {"jpeg": None, "zaman": 0.0}


def mesaj(c, userdata, msg):
    t = msg.topic
    if t == "gorme/yz/kare":                      # resim: metin değil, olduğu gibi sakla
        son_kare["jpeg"], son_kare["zaman"] = bytes(msg.payload), time.time()
        return
    veri = msg.payload.decode("utf-8", "ignore")
    with lock:
        if t == "gorme/pi/durum":
            durum["pi"] = veri
        elif t == "gorme/pi/calisma_modu":
            durum["calisma"] = veri
        elif t == "gorme/laptop/durum":
            durum["laptop"] = veri
        elif t == "gorme/laptop/kamera":
            durum["kamera"] = veri
        elif t == "gorme/pi/telemetri":
            durum["telemetri"] = json.loads(veri)
            _son["cpu"] = durum["telemetri"].get("cpu_sicaklik_c")
        elif t == "gorme/laptop/durum_verisi":
            durum["veri"] = json.loads(veri)
            _son["en_yakin_m"] = durum["veri"].get("en_yakin_m")
            _son["fps"] = durum["veri"].get("fps")
        elif t == "gorme/laptop/ayarlar":
            durum["ayarlar"] = json.loads(veri)
        elif t == "gorme/laptop/uyari":
            uyarilar.appendleft(json.loads(veri))
        # geçmişe saniyede bir nokta ekle
        simdi = time.time()
        if simdi - _son_kayit[0] >= 1.0:
            _son_kayit[0] = simdi
            gecmis.append((round(simdi, 1), _son["en_yakin_m"], _son["fps"], _son["cpu"]))


istemci = None
if mqtt is not None:
    istemci = yeni_istemci("gorme-panel")
    istemci.on_connect = baglandi
    istemci.on_disconnect = koptu
    istemci.on_message = mesaj
    istemci.reconnect_delay_set(min_delay=1, max_delay=10)
    istemci.connect_async(MQTT_HOST, MQTT_PORT, keepalive=10)
    istemci.loop_start()


@app.get("/api/durum")
def api_durum():
    with lock:
        return jsonify({**durum, "uyarilar": list(uyarilar), "gecmis": list(gecmis), "simdi": time.time(),
                        "kare_zamani": son_kare["zaman"]})


@app.get("/api/kare")
def api_kare():
    if not son_kare["jpeg"]:
        return "", 204
    return son_kare["jpeg"], 200, {"Content-Type": "image/jpeg", "Cache-Control": "no-store"}


KLASOR = os.path.dirname(os.path.abspath(__file__))
laptop_programi = [None]          # panelin başlattığı main.py süreci


def yayin_hazir_mi(zaman_asimi=60):
    """Pi'deki görüntü yayını (8000 portu) açılana kadar bekler."""
    son = time.time() + zaman_asimi
    host = MQTT_HOST
    while time.time() < son:
        try:
            with socket.create_connection((host, 8000), timeout=2):
                return True
        except OSError:
            time.sleep(1)
    return False


def laptop_modunu_baslat():
    """Panelden laptop moduna geçince: Pi yayını açılınca main.py'yi yeni bir pencerede başlatır."""
    if laptop_programi[0] and laptop_programi[0].poll() is None:
        return                                    # panelin başlattığı program zaten çalışıyor
    if not yayin_hazir_mi():                      # yayın, Pi'deki yapay zekâ durunca açılır
        print("[PANEL] Pi görüntü yayını açılmadı, laptop programı başlatılamadı.")
        return
    time.sleep(1.5)
    if durum.get("laptop") == "online":
        return                                    # laptopta başka bir pencerede zaten çalışıyor
    env = dict(os.environ, KAMERA=f"http://{MQTT_HOST}:8000/stream.mjpg", MQTT_HOST=MQTT_HOST)
    bayrak = subprocess.CREATE_NEW_CONSOLE if os.name == "nt" else 0
    laptop_programi[0] = subprocess.Popen([sys.executable, "main.py"], cwd=KLASOR, env=env, creationflags=bayrak)
    print("[PANEL] Laptop programı başlatıldı.")


@app.post("/api/komut")
def api_komut():
    k = request.get_json(force=True)
    izinli = {"mod": "gorme/cmd/mod", "esik": "gorme/cmd/esik", "led": "gorme/cmd/led",
              "calisma": "gorme/cmd/calisma_modu", "derinlik": "gorme/cmd/derinlik"}
    if k.get("tur") not in izinli or istemci is None or not durum["broker"]:
        return jsonify({"ok": False}), 400
    istemci.publish(izinli[k["tur"]], str(k.get("deger", "")), qos=1)
    if k["tur"] == "calisma" and k.get("deger") == "laptop":
        threading.Thread(target=laptop_modunu_baslat, daemon=True).start()
    return jsonify({"ok": True})


@app.get("/")
def sayfa():
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "panel.html"), encoding="utf-8") as f:
        return f.read()


if __name__ == "__main__":
    print(f"Panel: http://localhost:5000   (MQTT: {MQTT_HOST}:{MQTT_PORT})")
    app.run(host="0.0.0.0", port=5000, debug=False, threaded=True)
