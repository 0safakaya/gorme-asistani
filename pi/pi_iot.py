"""Raspberry Pi tarafı IoT düğümü (gorme-iot servisi olarak çalışır).

Görevleri:
  - Sensör okuma (ZAMANLAYICI, 1 sn periyot): işlemci sıcaklık sensörü, Wi-Fi sinyal gücü (RSSI),
    kamera yayını servisinin durumu, çalışma süresi.  -> MQTT: gorme/pi/telemetri (JSON)
  - Aktüatör: Pi'nin üzerindeki yeşil ACT LED'i.
      * Laptop'tan tehlike uyarısı gelince  -> 2 sn hızlı yanıp söner
      * Panelden "test" komutu gelince       -> 5 kez yanıp söner
      * Laptop bağlantısı yoksa (LWT)        -> yavaş yanıp söner (kullanıcı/yardımcı sistemin
                                               uyarı veremediğini LED'den anlar; Wi-Fi'siz yerel davranış)
  - LWT: Pi düşerse broker herkese gorme/pi/durum = offline bildirir.
  - Kesme: Linux sinyalleri (SIGTERM/SIGINT) yakalanır; servis durdurulunca LED eski hâline
    döner ve "offline" yayınlanır.

LED'e yazmak için root gerekir; servis root olarak çalışır.
"""
import json
import os
import signal
import subprocess
import threading
import time

import paho.mqtt.client as mqtt

BROKER = "localhost"
PERIYOT_SN = 1.0

T_DURUM = "gorme/pi/durum"
T_TELEMETRI = "gorme/pi/telemetri"
T_CMD_LED = "gorme/cmd/led"
T_LAPTOP_DURUM = "gorme/laptop/durum"
T_LAPTOP_UYARI = "gorme/laptop/uyari"
T_CMD_CALISMA = "gorme/cmd/calisma_modu"     # panelden: "pi" (gömülü mod) / "laptop"
T_CALISMA = "gorme/pi/calisma_modu"          # şu anki mod (Pi bildirir)

# Pi 3'te yeşil LED'in adı çekirdeğe göre "ACT" ya da "led0" olur
LED_DIR = next((f"/sys/class/leds/{n}" for n in ("ACT", "led0") if os.path.isdir(f"/sys/class/leds/{n}")), None)


# ---------------- Sensörler ----------------
def cpu_sicaklik():
    """BCM2837 işlemcinin dahili sıcaklık sensörü (°C)."""
    try:
        with open("/sys/class/thermal/thermal_zone0/temp") as f:
            return round(int(f.read().strip()) / 1000, 1)
    except (OSError, ValueError):
        return None


def wifi_rssi():
    """Wi-Fi alıcısının ölçtüğü sinyal gücü (dBm). /proc/net/wireless'tan okunur."""
    try:
        with open("/proc/net/wireless") as f:
            for satir in f.readlines()[2:]:
                parcalar = satir.split()
                if parcalar and parcalar[0].startswith("wlan"):
                    return float(parcalar[3].rstrip("."))
    except (OSError, ValueError, IndexError):
        pass
    return None


def kamera_servisi_aktif():
    try:
        r = subprocess.run(["systemctl", "is-active", "--quiet", "gorme-kamera"], timeout=3)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def servis_aktif(ad):
    try:
        return subprocess.run(["systemctl", "is-active", "--quiet", ad], timeout=3).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def calisma_modu_degistir(mod):
    """Gömülü mod <-> laptop modu. gorme-ai ile gorme-kamera birbirini dışlar (Conflicts=),
    birini başlatmak diğerini durdurur."""
    servis = "gorme-ai" if mod == "pi" else "gorme-kamera"
    print("Çalışma modu:", mod, flush=True)
    subprocess.run(["systemctl", "start", servis], timeout=30)
    time.sleep(1)
    calisma_modu_yayinla()


def calisma_modu_yayinla():
    if bagli.is_set():
        client.publish(T_CALISMA, "pi" if servis_aktif("gorme-ai") else "laptop", qos=1, retain=True)


def calisma_suresi_sn():
    try:
        with open("/proc/uptime") as f:
            return int(float(f.read().split()[0]))
    except (OSError, ValueError):
        return None


# ---------------- Aktüatör: ACT LED ----------------
class Led:
    """LED'in davranışını tek bir arka plan iş parçacığı yönetir; öncelik sırası:
    kısa süreli desen (uyarı / test) > laptop yoksa yavaş yanıp sönme > normal (kapalı)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.desen_bitis = 0.0          # kısa desenin bitiş zamanı
        self.desen_aralik = 0.1         # kısa desenin yanıp sönme yarım periyodu
        self.laptop_yok = True
        self.calisiyor = True
        self.eski_trigger = None
        if LED_DIR:
            try:
                with open(f"{LED_DIR}/trigger") as f:
                    t = f.read()
                self.eski_trigger = t[t.index("[") + 1:t.index("]")]
                self._yaz("trigger", "none")
            except (OSError, ValueError):
                pass
        threading.Thread(target=self._dongu, daemon=True).start()

    def _yaz(self, dosya, deger):
        if LED_DIR:
            try:
                with open(f"{LED_DIR}/{dosya}", "w") as f:
                    f.write(str(deger))
            except OSError:
                pass

    def desen(self, sure_sn, aralik_sn):
        with self.lock:
            self.desen_bitis = time.time() + sure_sn
            self.desen_aralik = aralik_sn

    def _dongu(self):
        acik = False
        while self.calisiyor:
            with self.lock:
                kisa = time.time() < self.desen_bitis
                aralik = self.desen_aralik if kisa else 0.5
                laptop_yok = self.laptop_yok
            if kisa or laptop_yok:
                acik = not acik
            else:
                acik = False
            self._yaz("brightness", 1 if acik else 0)
            time.sleep(aralik)

    def birak(self):
        self.calisiyor = False
        time.sleep(0.6)
        if self.eski_trigger:
            self._yaz("trigger", self.eski_trigger)


led = Led()


# ---------------- MQTT ----------------
def yeni_istemci(client_id):
    try:
        return mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
    except AttributeError:
        return mqtt.Client(client_id=client_id)


client = yeni_istemci("gorme-pi")
client.will_set(T_DURUM, "offline", qos=1, retain=True)
bagli = threading.Event()


def baglandi(c, userdata, flags, rc, *args):
    bagli.set()
    c.publish(T_DURUM, "online", qos=1, retain=True)
    c.subscribe([(T_CMD_LED, 1), (T_LAPTOP_DURUM, 1), (T_LAPTOP_UYARI, 1), (T_CMD_CALISMA, 1)])
    print("MQTT bağlandı")


def koptu(c, userdata, *args):
    bagli.clear()
    led.laptop_yok = True


def mesaj(c, userdata, msg):
    veri = msg.payload.decode("utf-8", "ignore").strip()
    if msg.topic == T_CMD_CALISMA and veri in ("pi", "laptop"):
        threading.Thread(target=calisma_modu_degistir, args=(veri,), daemon=True).start()
    elif msg.topic == T_CMD_LED and veri == "test":
        led.desen(2.0, 0.2)                        # 5 kez yanıp sönme
    elif msg.topic == T_LAPTOP_DURUM:
        led.laptop_yok = (veri != "online")
    elif msg.topic == T_LAPTOP_UYARI:
        try:
            if json.loads(veri).get("tehlike"):
                led.desen(2.0, 0.08)               # tehlike: hızlı yanıp sönme
        except ValueError:
            pass


client.on_connect = baglandi
client.on_disconnect = koptu
client.on_message = mesaj
client.reconnect_delay_set(min_delay=1, max_delay=10)


# ---------------- Zamanlayıcı: periyodik sensör okuma ve yayın ----------------
_son_kamera_kontrol = 0.0
_kamera_aktif = False
_zamanlayici = None


def periyodik():
    global _son_kamera_kontrol, _kamera_aktif, _zamanlayici
    try:
        simdi = time.time()
        if simdi - _son_kamera_kontrol >= 5:          # servis durumu 5 sn'de bir yeter
            _kamera_aktif = kamera_servisi_aktif()
            _son_kamera_kontrol = simdi
            calisma_modu_yayinla()
        if bagli.is_set():
            veri = {"zaman": round(simdi, 2), "cpu_sicaklik_c": cpu_sicaklik(), "wifi_rssi_dbm": wifi_rssi(),
                    "kamera_yayini": _kamera_aktif, "calisma_suresi_sn": calisma_suresi_sn()}
            client.publish(T_TELEMETRI, json.dumps(veri), qos=0)
    finally:
        if not durduruluyor.is_set():
            _zamanlayici = threading.Timer(PERIYOT_SN, periyodik)
            _zamanlayici.daemon = True
            _zamanlayici.start()


# ---------------- Kesme: Linux sinyalleri ----------------
durduruluyor = threading.Event()


def sinyal_geldi(signum, frame):
    """systemctl stop / Ctrl+C gelince çağrılır: temiz kapanış."""
    durduruluyor.set()


signal.signal(signal.SIGTERM, sinyal_geldi)
signal.signal(signal.SIGINT, sinyal_geldi)

if __name__ == "__main__":
    client.connect_async(BROKER, 1883, keepalive=10)
    client.loop_start()
    periyodik()
    print("Pi IoT düğümü çalışıyor (durdurmak için Ctrl+C)")
    durduruluyor.wait()
    if _zamanlayici:
        _zamanlayici.cancel()
    try:
        client.publish(T_DURUM, "offline", qos=1, retain=True).wait_for_publish(1)
    except Exception:
        pass
    client.loop_stop()
    client.disconnect()
    led.birak()
    print("Durduruldu.")
