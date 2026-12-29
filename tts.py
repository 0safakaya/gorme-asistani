"""
Ses motoru: Microsoft Edge'in Türkçe sinir ağı sesi (edge-tts) + yerel önbellek + yedek ses (pyttsx3)

Mantık:
  1) Cümle önbellekte (ses_onbellek/) varsa -> internetsiz, anında çalar.
  2) Yoksa -> o an yedek ses (pyttsx3) konuşur, arka planda cümle edge-tts ile üretilip
     önbelleğe alınır. Bir sonraki sefere hazır olur.
  3) Hiç internet yoksa ve önbellek boşsa sadece yedek ses kullanılır.

Önbelleği önceden doldurmak için (internet varken, bir kez): python pregenerate.py

Ayarlar (isteğe bağlı, PowerShell):
  $env:SES_ADI  = "tr-TR-AhmetNeural"     # erkek ses (varsayılan: tr-TR-EmelNeural, kadın)
  $env:SES_HIZI = "+20%"                  # konuşma hızı
"""
import asyncio
import hashlib
import os
import threading
import time
from pathlib import Path

CACHE_DIR = Path("ses_onbellek")
VOICE = os.environ.get("SES_ADI", "tr-TR-EmelNeural")
RATE = os.environ.get("SES_HIZI", "+10%")


def cache_path(text: str) -> Path:
    key = f"{VOICE}|{RATE}|{text}".encode("utf-8")
    return CACHE_DIR / (hashlib.md5(key).hexdigest() + ".mp3")


def fetch_to_cache(text: str) -> bool:
    """edge-tts ile cümleyi üretip önbelleğe yazar. Başarılıysa True."""
    path = cache_path(text)
    if path.exists() and path.stat().st_size > 0:
        return True
    try:
        import edge_tts
    except ImportError:
        return False
    try:
        CACHE_DIR.mkdir(exist_ok=True)

        async def _uret():
            await edge_tts.Communicate(text, VOICE, rate=RATE).save(str(path))

        asyncio.run(_uret())
        if path.exists() and path.stat().st_size > 0:
            return True
        path.unlink(missing_ok=True)
        return False
    except Exception as e:
        path.unlink(missing_ok=True)
        print("[SES] Üretilemedi (internet yok olabilir):", str(e)[:120])
        return False


class VoiceEngine:
    def __init__(self):
        CACHE_DIR.mkdir(exist_ok=True)
        self.mixer = None
        try:
            import pygame
            pygame.mixer.init()
            self.mixer = pygame.mixer
        except Exception as e:
            print("[UYARI] pygame ses başlatılamadı:", e)

        self.fallback = None
        try:
            import pyttsx3
            self.fallback = pyttsx3.init()
            self.fallback.setProperty("rate", 175)
            for v in self.fallback.getProperty("voices"):
                name = (v.name + " " + str(v.languages)).lower()
                if "tr" in name or "turk" in name or "türk" in name:
                    self.fallback.setProperty("voice", v.id)
                    break
        except Exception as e:
            print("[UYARI] Yedek ses başlatılamadı:", e)

        self._pending = set()
        self._lock = threading.Lock()

    def _arka_planda_uret(self, text):
        with self._lock:
            if text in self._pending:
                return
            self._pending.add(text)

        def is_():
            fetch_to_cache(text)
            with self._lock:
                self._pending.discard(text)

        threading.Thread(target=is_, daemon=True).start()

    def say(self, text: str):
        """Konuşma bitene kadar bekler (Speaker iş parçacığından çağrılır)."""
        path = cache_path(text)
        if self.mixer and path.exists() and path.stat().st_size > 0:
            try:
                self.mixer.music.load(str(path))
                self.mixer.music.play()
                while self.mixer.music.get_busy():
                    time.sleep(0.02)
                return
            except Exception as e:
                print("[UYARI] Önbellekten çalınamadı:", e)
        # Önbellekte yok: yedek sesle konuş, arkada üret
        self._arka_planda_uret(text)
        if self.fallback:
            self.fallback.say(text)
            self.fallback.runAndWait()

    def stop(self):
        """Acil uyarı gelince çalan sesi keser (yalnızca önbellekten çalanı)."""
        if self.mixer:
            try:
                self.mixer.music.stop()
            except Exception:
                pass
