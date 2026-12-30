"""
Kalıp uyarı cümlelerini önceden üretip ses_onbellek/ klasörüne kaydeder
(evde, internet varken bir kez çalıştırın). Sonra program internetsiz de aynı sesle konuşur.

Kullanım:
  python pregenerate.py           -> tüm cümleler (yaklaşık 400, birkaç dakika sürer)
  python pregenerate.py --hizli   -> yalnızca acil ("Dikkat!") ve özel model cümleleri (yaklaşık 100)
"""
import sys
from concurrent.futures import ThreadPoolExecutor

SIDES = ["solunda", "önünde", "sağında"]


def build_phrases(classes, custom_models, quick=False):
    phrases = ["Sistem hazır", "Kamera bağlantısı kesildi", "Kamera bağlantısı geri geldi",
               "Dikkat! önünde engel, çok yakın"]       # derinlik modeli (tanınmayan engel)
    # Genel model: 20 sınıf (main.py'deki konuşma kalıplarıyla birebir aynı)
    for tr_name, _ in classes.values():
        for side in SIDES:
            phrases.append(f"Dikkat! {side} {tr_name}, çok yakın")
            phrases.append(f"{side} {tr_name}")          # mesafesi bilinmeyen (kenardan kesik) nesne
            if not quick:
                for d in range(2, 7):
                    phrases.append(f"{side} {tr_name}, {d} metre")
    # Özel modeller: merdiven, çukur, kapı, kaldırım
    for _, cmap in custom_models:
        for cfg in cmap.values():
            for side in SIDES:
                phrases.append(f"{side} {cfg['ad']}")
                phrases.append(f"{side} {cfg['ad']}, yakın")
                if cfg["acil"]:
                    phrases.append(f"Dikkat! {side} {cfg['ad']}, yakın")
    return list(dict.fromkeys(phrases))


if __name__ == "__main__":
    from main import CLASSES, CUSTOM_MODELS
    from tts import cache_path, fetch_to_cache, VOICE

    quick = "--hizli" in sys.argv
    phrases = build_phrases(CLASSES, CUSTOM_MODELS, quick)
    eksik = [p for p in phrases if not cache_path(p).exists()]
    print(f"Ses: {VOICE} | {len(phrases)} cümle, {len(eksik)} tanesi üretilecek.")

    ok = 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        for i, (p, sonuc) in enumerate(zip(eksik, pool.map(fetch_to_cache, eksik)), 1):
            ok += bool(sonuc)
            print(f"[{i}/{len(eksik)}] {'OK  ' if sonuc else 'HATA'} {p}")
    print(f"\nBitti: {ok}/{len(eksik)} yeni cümle önbelleğe alındı. Hata varsa internet bağlantısını kontrol edip tekrar çalıştırın.")
