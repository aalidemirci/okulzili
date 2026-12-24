from __future__ import annotations

from array import array
import hashlib
from datetime import datetime
from pathlib import Path
import threading
import uuid
import wave

from .audio import (
    MAX_MUSIC_DURATION_SECONDS,
    PlatformAudioBackend,
    scale_pcm16,
    validate_wave,
)


def scaled_wave(source: Path, destination: Path, volume_percent: int) -> Path:
    """Create a cached PCM16 copy with a hard volume ceiling."""
    volume = max(0, min(40, int(volume_percent))) / 100.0
    with wave.open(str(source), "rb") as input_wave:
        if input_wave.getcomptype() != "NONE" or input_wave.getsampwidth() != 2:
            raise ValueError("Teneffüs müziği PCM16 WAV biçiminde olmalıdır.")
        parameters = input_wave.getparams()
        samples = array("h")
        samples.frombytes(input_wave.readframes(input_wave.getnframes()))
    samples = scale_pcm16(samples, volume)
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Benzersiz ad: aynı hedefe eşzamanlı iki ölçekleme birbirinin geçici
    # dosyasını ezmez/silmez (U14).
    temporary = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.yeni")
    try:
        with wave.open(str(temporary), "wb") as output_wave:
            output_wave.setparams(parameters)
            output_wave.writeframes(samples.tobytes())
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return destination


class RecessMusicManager:
    """Low-priority looping playback that critical bells can pre-empt."""

    def __init__(self, cache_dir: Path) -> None:
        self.backend = PlatformAudioBackend()
        self.cache_dir = cache_dir
        self._lock = threading.Lock()
        self._generation = 0
        self._active = False
        self._cancel = threading.Event()
        # Son start() çağrısı dosya yüzünden reddedildiyse Türkçe gerekçesi;
        # çağıran (uygulama) günlüğe ve uyarı paneline düşürür.
        self.last_error = ""

    def _cache_path(self, source: Path, volume_percent: int) -> Path:
        """Kopyanın adı kaynağın içeriğine bağlıdır.

        Yalnız ada ve değişiklik saatine bakılsaydı, yerine daha eski tarihli
        bir dosya konduğunda (yedekten geri yükleme) önceki müzik çalardı.
        """
        stat = source.stat()
        volume = max(0, min(40, int(volume_percent)))
        key = hashlib.sha256(
            f"{source.resolve()}|{stat.st_mtime_ns}|{stat.st_size}|{volume}".encode("utf-8")
        ).hexdigest()[:16]
        return self.cache_dir / f"{source.stem}-yuzde-{volume}-{key}.wav"

    def _drop_old_copies(self, source: Path, keep: Path) -> None:
        """Aynı parçanın önceki kopyalarını siler; uzun müzikte her biri yüzlerce MB olabilir."""
        for item in self.cache_dir.glob("*.wav"):
            if item != keep and item.name.startswith(f"{source.stem}-yuzde-"):
                try:
                    item.unlink()
                except OSError:
                    continue

    @property
    def active(self) -> bool:
        with self._lock:
            return self._active

    def start(
        self,
        source: Path,
        device_id: str,
        volume_percent: int,
        stop_at: datetime,
    ) -> bool:
        """Müziği arka planda başlatır; ``True`` başlatma isteğinin kabul edildiğini söyler.

        Ölçekleme (uzun bir parçada saniyeler sürebilir) çağıran iş parçacığında
        değil işçide yapılır; Tk ana döngüsü donmaz (D5).

        ``False`` dönerse ve neden dosyaysa (yok, bozuk, 16 bit PCM değil,
        ``MAX_MUSIC_DURATION_SECONDS`` sınırından uzun) gerekçe ``last_error``
        alanındadır; süre dolmuşsa (``stop_at`` geçmiş) alan boş kalır.
        """
        self.last_error = ""
        if stop_at <= datetime.now():
            return False
        # Müzik için süre sınırı zil/tören sınırından (15 dk) geniştir.
        valid, detail = validate_wave(source, max_duration_seconds=MAX_MUSIC_DURATION_SECONDS)
        if not valid:
            self.last_error = detail
            return False
        try:
            cached = self._cache_path(source, volume_percent)
        except OSError as exc:
            self.last_error = f"Ses dosyası okunamıyor: {exc}"
            return False
        self.stop()
        with self._lock:
            self._generation += 1
            generation = self._generation
            cancel = threading.Event()
            self._cancel = cancel
            self._active = True

        def worker() -> None:
            try:
                if not cached.exists():
                    scaled_wave(source, cached, volume_percent)
                    self._drop_old_copies(source, cached)
                while datetime.now() < stop_at:
                    # İptal denetimi ile arka uç hazırlığı stop() ile aynı kilit
                    # altında: araya düşen durdurma, hazırlığın bayrağı
                    # temizlemesiyle kaybolup parçayı baştan çaldıramaz (U14).
                    with self._lock:
                        if cancel.is_set() or generation != self._generation:
                            break
                        self.backend.prepare_playback()
                    if not self.backend.is_device_available(device_id):
                        break
                    self.backend.play_file(cached, device_id)
            except Exception:
                pass
            finally:
                with self._lock:
                    if generation == self._generation:
                        self._active = False

        def watchdog() -> None:
            remaining = max(0.0, (stop_at - datetime.now()).total_seconds())
            if remaining and cancel.wait(remaining):
                return
            with self._lock:
                current = generation == self._generation
            if current:
                self.stop()

        threading.Thread(target=worker, name="teneffus-muzigi", daemon=True).start()
        threading.Thread(target=watchdog, name="teneffus-muzigi-sure", daemon=True).start()
        return True

    def stop(self) -> bool:
        with self._lock:
            was_active = self._active
            self._cancel.set()
            self._generation += 1
            self._active = False
            # Kilit altında: işçinin "iptal denetimi + hazırlık" adımıyla yarışmaz.
            self.backend.stop_playback()
        return was_active
