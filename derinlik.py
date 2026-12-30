"""Derinlik tahmini ile "tanınmayan engel" uyarısı (yalnızca PC modu).

YOLO yalnızca eğitildiği nesneleri tanır. Duvar, direk, kapalı kapı, karton kutu gibi
sınıfı olmayan bir şey önümüzdeyse YOLO susar. Bu modül her kare için piksel piksel
uzaklık (metre) tahmin eden bir derinlik modeli kullanır ve nesnenin NE olduğuna bakmadan
"önündeki koridor"da yakın bir şey olup olmadığını söyler.

Model: Depth Anything V2 Small, iç mekân metrik sürümü (Hypersim ile ince ayarlı).
Çıktısı doğrudan metredir. İlk çalıştırmada Hugging Face'ten iner (~100 MB), sonra önbellekten açılır.

Çalışma şekli:
- Ana döngüyü yavaşlatmamak için ayrı bir iş parçacığında, en sık DERINLIK_ARALIK_SN'de bir çalışır.
- Ana döngü her kareyi gonder() ile bırakır, son sonucu sonuc() ile okur.
- Model yüklenemezse (internet yok, kütüphane yok) sessizce kapalı kalır; sistem eskisi gibi çalışır.
"""
import threading
import time

import cv2
import numpy as np

DERINLIK_MODEL = "depth-anything/Depth-Anything-V2-Metric-Indoor-Small-hf"
GIRIS_BOYUT = (252, 448)        # (yükseklik, genişlik) 14'ün katı, 16:9; küçük tuttuk ki hızlı olsun
DERINLIK_ARALIK_SN = 0.25       # en fazla saniyede 4 derinlik hesabı
KORIDOR_X = (0.35, 0.65)        # "önünde" bölgesi: görüntünün ortadaki dilimi (genişlik oranı)
KORIDOR_Y = (0.10, 0.95)        # üstteki tavan/lamba bölgesini dışarıda bırak
YAKIN_ORAN_MIN = 0.08           # koridorun en az %8'i eşikten yakınsa engel var say (tek piksel gürültüsü sayılmaz)
SONUC_OMRU_SN = 1.0             # bundan eski derinlik sonucu kullanılmaz
TORCH_IS_PARCACIGI = 2          # derinlik modeli için işlemci çekirdeği (YOLO'ya da yer kalsın)

_ORTALAMA = np.array([0.485, 0.456, 0.406], np.float32)
_SAPMA = np.array([0.229, 0.224, 0.225], np.float32)


class DerinlikAlgilayici:
    def __init__(self, model_id=DERINLIK_MODEL, model=None):
        """model: test için hazır bir model verilebilir; verilmezse model_id'den yüklenir."""
        self.model_id = model_id
        self.model = model
        self.hazir = False
        self.hata = None
        self._kare = None
        self._kare_t = 0.0
        self._son = None                  # son sonuç sözlüğü
        self._cv = threading.Condition()
        self.sure_ms = 0.0
        threading.Thread(target=self._calis, daemon=True).start()

    # --- model yükleme ---
    def _yukle(self):
        import torch
        torch.set_num_threads(TORCH_IS_PARCACIGI)
        if self.model is None:
            from transformers import AutoModelForDepthEstimation
            print("[DERİNLİK] Model yükleniyor (ilk seferde internetten iner, ~100 MB)...")
            self.model = AutoModelForDepthEstimation.from_pretrained(self.model_id)
        self.model.eval()
        self._torch = torch
        # ısınma: ilk çalıştırma yavaştır, uyarı geciktirmesin
        with torch.inference_mode():
            self.model(pixel_values=torch.zeros(1, 3, *GIRIS_BOYUT))
        self.hazir = True
        print("[DERİNLİK] Model hazır. Panelden \"Tanınmayan engel: Açık\" ile kullanılabilir.")

    # --- ana döngünün çağırdıkları ---
    def gonder(self, frame_bgr):
        """En son kareyi bırakır (kopyalamadan önce küçültür, ana döngüyü bekletmez)."""
        if not self.hazir:
            return
        kucuk = cv2.resize(frame_bgr, (GIRIS_BOYUT[1], GIRIS_BOYUT[0]), interpolation=cv2.INTER_AREA)
        with self._cv:
            self._kare, self._kare_t = kucuk, time.time()
            self._cv.notify()

    def sonuc(self, esik_m):
        """Son derinlik ölçümüne göre koridordaki durumu döndürür ya da None (sonuç yok/bayat).
        Dönen: {"engel": bool, "en_yakin_m", "yakin_oran", "kutu": (x1, y1, x2, y2) oransal ya da None}
        kutu: koridora değen yakın bölgenin gerçek sınırı (duvarsa geniş, direkse ince çıkar)."""
        s = self._son
        if s is None or time.time() - s["t"] > SONUC_OMRU_SN:
            return None
        kor = s["koridor"]
        yakin_oran = float((kor < esik_m).mean())
        engel = yakin_oran >= YAKIN_ORAN_MIN
        kutu, en_yakin = None, s["en_yakin_m"]
        if engel:
            harita = s["harita"]
            hh, ww = harita.shape
            maske = (harita < esik_m).astype(np.uint8)
            maske = cv2.morphologyEx(maske, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))   # tek tük gürültüyü sil
            n, etiket, stats, _ = cv2.connectedComponentsWithStats(maske, connectivity=8)
            kx1, ky1 = int(KORIDOR_X[0] * ww), int(KORIDOR_Y[0] * hh)
            kx2, ky2 = int(KORIDOR_X[1] * ww), int(KORIDOR_Y[1] * hh)
            kor_etiket = etiket[ky1:ky2, kx1:kx2]
            # koridorda en çok yer kaplayan yakın parça = önümüzdeki engel
            sayim = np.bincount(kor_etiket.ravel(), minlength=n)
            sayim[0] = 0
            if sayim.max() > 0:
                i = int(sayim.argmax())
                x, y, bw, bh = stats[i, :4]
                kutu = (x / ww, y / hh, (x + bw) / ww, (y + bh) / hh)
                en_yakin = float(np.percentile(harita[etiket == i], 5))
        return {"en_yakin_m": en_yakin, "yakin_oran": yakin_oran, "engel": engel, "kutu": kutu}

    # --- arka plan iş parçacığı ---
    def _calis(self):
        try:
            self._yukle()
        except Exception as e:                       # internet yok / transformers kurulu değil
            self.hata = str(e)
            print(f"[DERİNLİK] Model yüklenemedi, derinlik uyarısı kapalı: {e}")
            return
        torch = self._torch
        son_calisma = 0.0
        while True:
            with self._cv:
                while self._kare is None:
                    self._cv.wait()
                kare, self._kare = self._kare, None
            bekle = DERINLIK_ARALIK_SN - (time.time() - son_calisma)
            if bekle > 0:
                time.sleep(bekle)
            son_calisma = time.time()
            t0 = time.time()
            rgb = cv2.cvtColor(kare, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
            x = ((rgb - _ORTALAMA) / _SAPMA).transpose(2, 0, 1)[None]
            with torch.inference_mode():
                d = self.model(pixel_values=torch.from_numpy(np.ascontiguousarray(x))).predicted_depth
            derinlik = d[0].float().numpy()            # metre, (yükseklik, genişlik)
            if derinlik.shape != GIRIS_BOYUT:
                derinlik = cv2.resize(derinlik, (GIRIS_BOYUT[1], GIRIS_BOYUT[0]))
            hh, ww = derinlik.shape
            koridor = derinlik[int(KORIDOR_Y[0] * hh):int(KORIDOR_Y[1] * hh),
                               int(KORIDOR_X[0] * ww):int(KORIDOR_X[1] * ww)]
            self.sure_ms = (time.time() - t0) * 1000
            self._son = {"t": time.time(), "koridor": koridor,
                         "en_yakin_m": float(np.percentile(koridor, 5)), "harita": derinlik}


def koridor_kutusu(w, h):
    """Kare üzerinde koridorun piksel kutusu (çizim ve YOLO kutularıyla karşılaştırma için)."""
    return (int(KORIDOR_X[0] * w), int(KORIDOR_Y[0] * h), int(KORIDOR_X[1] * w), int(KORIDOR_Y[1] * h))
