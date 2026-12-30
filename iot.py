"""Laptop tarafı IoT bağlantısı (MQTT).

- Ana programın durumunu bir ZAMANLAYICI ile her 1 saniyede bir yayınlar (gorme/laptop/durum_verisi).
- Söylenen her uyarıyı anında yayınlar (gorme/laptop/uyari).
- İzleme panelinden gelen komutları dinler (gorme/cmd/mod, gorme/cmd/esik).
- Bağlantı koparsa paho-mqtt arka planda kendisi yeniden bağlanır; ana program bundan etkilenmez.
  MQTT kurulu değilse ya da broker'a ulaşılamazsa sistem IoT olmadan çalışmaya devam eder.
"""
import json
import os
import threading
import time

try:
    import paho.mqtt.client as mqtt
except ImportError:          # paho-mqtt kurulu değilse IoT kapalı çalışırız
    mqtt = None

MQTT_HOST = os.environ.get("MQTT_HOST", "gorme.local")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "1883"))
YAYIN_ARALIGI_SN = 1.0       # durum verisinin gönderilme periyodu (zamanlayıcı)

T_DURUM = "gorme/laptop/durum"            # online / offline (LWT)
T_VERI = "gorme/laptop/durum_verisi"      # JSON: fps, işlem süresi, nesneler...
T_UYARI = "gorme/laptop/uyari"            # JSON: söylenen cümle, tehlike mi
T_KAMERA = "gorme/laptop/kamera"          # "bagli" / "kesildi"
T_CMD_MOD = "gorme/cmd/mod"               # "normal" / "sadece_tehlike"
T_CMD_ESIK = "gorme/cmd/esik"             # tehlike mesafesi, metre (1.5 / 2.0 / 2.5)
T_CMD_DERINLIK = "gorme/cmd/derinlik"     # "acik" / "kapali": tanınmayan engel (derinlik) uyarısı
T_CMD_CALISMA = "gorme/cmd/calisma_modu"  # "pi" gelirse laptop programı kapanır (yapay zekâ Pi'ye geçer)

ESIK_SECENEKLERI = (1.5, 2.0, 2.5)


def yeni_istemci(client_id):
    """paho-mqtt 1.x ve 2.x ile aynı şekilde çalışan istemci oluşturur."""
    try:
        return mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
    except AttributeError:
        return mqtt.Client(client_id=client_id)


class IoT:
    def __init__(self, ayarlar):
        """ayarlar: ana programla paylaşılan sözlük. Panel komutları burayı değiştirir:
        {"mod": "normal" | "sadece_tehlike", "esik": 1.5}"""
        self.ayarlar = ayarlar
        self.lock = threading.Lock()
        self.durum = {}                  # ana programın son durumu
        self.bagli = False
        self._kamera_son = None       # son kamera durumu: MQTT yeniden bağlanınca tekrar yayınlanır
        self.client = None
        self._timer = None
        self._durdu = False
        if mqtt is None:
            print("[IoT] paho-mqtt kurulu değil, IoT kapalı.")
            return
        self.client = yeni_istemci("gorme-laptop")
        self.client.will_set(T_DURUM, "offline", qos=1, retain=True)   # LWT: biz düşersek broker söyler
        self.client.on_connect = self._baglandi
        self.client.on_disconnect = self._koptu
        self.client.on_message = self._mesaj
        self.client.reconnect_delay_set(min_delay=1, max_delay=10)
        try:
            self.client.connect_async(MQTT_HOST, MQTT_PORT, keepalive=10)
            self.client.loop_start()     # ağ işleri ayrı iş parçacığında
        except Exception as e:
            print("[IoT] Broker'a bağlanılamadı:", e)
        self._zamanla()

    # --- MQTT olayları ---
    def _baglandi(self, client, userdata, flags, rc, *args):
        self.bagli = True
        print(f"[IoT] MQTT broker'a bağlandı ({MQTT_HOST}:{MQTT_PORT})")
        client.publish(T_DURUM, "online", qos=1, retain=True)
        client.subscribe([(T_CMD_MOD, 1), (T_CMD_ESIK, 1), (T_CMD_CALISMA, 1), (T_CMD_DERINLIK, 1)])
        self._ayarlari_yayinla()
        if self._kamera_son is not None:   # kopukken değişen kamera durumu kaybolmasın
            client.publish(T_KAMERA, self._kamera_son, qos=1, retain=True)

    def _koptu(self, client, userdata, *args):
        if self.bagli:
            print("[IoT] MQTT bağlantısı koptu, arka planda yeniden denenecek.")
        self.bagli = False

    def _mesaj(self, client, userdata, msg):
        veri = msg.payload.decode("utf-8", "ignore").strip()
        if msg.topic == T_CMD_CALISMA:
            if veri == "pi":
                print("[IoT] Panelden gömülü moda geçiş: laptop programı kapanıyor.")
                self.ayarlar["cikis"] = True
            return
        if msg.topic == T_CMD_DERINLIK and veri in ("acik", "kapali"):
            self.ayarlar["derinlik"] = veri
            print("[IoT] Panelden derinlik uyarısı:", veri)
        elif msg.topic == T_CMD_MOD and veri in ("normal", "sadece_tehlike"):
            self.ayarlar["mod"] = veri
            print("[IoT] Panelden mod:", veri)
        elif msg.topic == T_CMD_ESIK:
            try:
                esik = float(veri.replace(",", "."))
            except ValueError:
                return
            # yalnızca izin verilen değerler (kayıtlı ses cümleleriyle uyumlu kalsın)
            esik = min(ESIK_SECENEKLERI, key=lambda e: abs(e - esik))
            self.ayarlar["esik"] = esik
            print("[IoT] Panelden tehlike eşiği:", esik, "m")
        self._ayarlari_yayinla()

    def _ayarlari_yayinla(self):
        if self.client and self.bagli:
            self.client.publish("gorme/laptop/ayarlar",
                                json.dumps(self.ayarlar, ensure_ascii=False), qos=1, retain=True)

    # --- Zamanlayıcı: her YAYIN_ARALIGI_SN saniyede bir durum yayını ---
    def _zamanla(self):
        if self._durdu:
            return
        self._timer = threading.Timer(YAYIN_ARALIGI_SN, self._periyodik)
        self._timer.daemon = True
        self._timer.start()

    def _periyodik(self):
        try:
            if self.client and self.bagli:
                with self.lock:
                    veri = dict(self.durum)
                veri["zaman"] = round(time.time(), 2)
                veri["cihaz"] = "Laptop"
                veri.update(self.ayarlar)
                self.client.publish(T_VERI, json.dumps(veri, ensure_ascii=False), qos=0)
        finally:
            self._zamanla()

    # --- Ana programın çağırdıkları ---
    def durum_guncelle(self, **kw):
        with self.lock:
            self.durum.update(kw)

    def uyari(self, metin, tehlike):
        if self.client and self.bagli:
            self.client.publish(T_UYARI, json.dumps(
                {"zaman": round(time.time(), 2), "metin": metin, "tehlike": bool(tehlike)},
                ensure_ascii=False), qos=1)

    def kare(self, jpeg_bytes):
        """Panelde "kameranın gördüğü" kutusu için küçük bir JPEG resim."""
        if self.client and self.bagli:
            self.client.publish("gorme/yz/kare", jpeg_bytes, qos=0)

    def kamera(self, bagli):
        self._kamera_son = "bagli" if bagli else "kesildi"
        if self.client and self.bagli:
            self.client.publish(T_KAMERA, self._kamera_son, qos=1, retain=True)

    def kapat(self):
        self._durdu = True
        if self._timer:
            self._timer.cancel()
        if self.client:
            try:
                self.client.publish(T_DURUM, "offline", qos=1, retain=True).wait_for_publish(1)
            except Exception:
                pass
            self.client.loop_stop()
            self.client.disconnect()
