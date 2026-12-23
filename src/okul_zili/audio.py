from __future__ import annotations

from abc import ABC, abstractmethod
from array import array
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import io
import math
import os
from pathlib import Path
import platform
import shutil
import struct
import subprocess
import tempfile
import threading
import time as time_module
from typing import Callable, Iterable, Iterator
import uuid
import wave
import ctypes
from ctypes import wintypes


class AudioError(RuntimeError):
    pass


class PlaybackStopped(AudioError):
    """Kullanıcı isteğiyle kesilen oynatmayı normal hatalardan ayırır."""


class AudioBackend(ABC):
    @abstractmethod
    def is_device_available(self, device_id: str) -> bool:
        raise NotImplementedError

    @abstractmethod
    def play_file(self, path: Path, device_id: str) -> None:
        raise NotImplementedError

    @abstractmethod
    def play_fallback_beep(self, device_id: str) -> None:
        raise NotImplementedError

    def prepare_playback(self) -> None:
        """Yeni oynatma öncesinde önceki durdurma isteğini temizler."""

    def stop_playback(self) -> None:
        """Etkin oynatmayı mümkün olan en kısa sürede keser."""


def fallback_wave_bytes(duration_ms: int = 700, frequency: int = 880) -> bytes:
    sample_rate = 22_050
    frames = int(sample_rate * duration_ms / 1000)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(sample_rate)
        for index in range(frames):
            fade = min(1.0, index / 300, (frames - index) / 300)
            value = int(12_000 * fade * math.sin(2 * math.pi * frequency * index / sample_rate))
            output.writeframesraw(struct.pack("<h", value))
    return buffer.getvalue()


# İçe aktarmada/ön denetimde kabul edilen en uzun zil-tören sesi: paketteki en
# uzun kayıt ~182 sn (10 Kasım akışı); 15 dakika tören kayıtlarına bol pay
# bırakır (U8). Bu sınır YENİ yüklenen dosyalar içindir; veri klasöründe
# önceden duran daha uzun kayıt çalma anında reddedilmez (bkz. validate_wave).
MAX_WAVE_DURATION_SECONDS = 15 * 60
# Teneffüs müziği yuvaları için ayrı, daha geniş sınır: müzik zaten sıradaki
# zilden önce kesilir, uzun bir parça/derleme olağandır.
MAX_MUSIC_DURATION_SECONDS = 60 * 60
MIN_WAVE_SAMPLE_RATE = 8_000
MAX_WAVE_SAMPLE_RATE = 48_000
PLAYBACK_TIMEOUT_MARGIN_SECONDS = 15.0
# Çalma anının mutlak üst sınırı. Zaman aşımı dosyadaki GERÇEK veri süresinden
# türetilir (yanıltıcı başlık süreyi şişiremez) ve her durumda bu tavanla
# sınırlanır (U14); hiçbir çalma çalma kilidini bundan uzun tutamaz. İçe aktarma
# sınırından bilerek geniştir: eski sürümlerden kalan 15 dakikadan uzun kayıt
# zil saatinde yedek bipe düşmeden baştan sona çalabilsin.
MAX_PLAYBACK_SECONDS = 2 * 60 * 60
PLAYBACK_TIMEOUT_CAP_SECONDS = MAX_PLAYBACK_SECONDS + PLAYBACK_TIMEOUT_MARGIN_SECONDS
# Ölçeklenmiş ses kopyaları bu süreden sonra önbellekten temizlenir.
VOLUME_CACHE_MAX_AGE_DAYS = 30


@dataclass(frozen=True, slots=True)
class WaveInfo:
    """Bir WAV dosyasının başlık bilgisi ile dosyada gerçekten bulunan veri."""

    channels: int
    sample_width: int
    sample_rate: int
    header_frames: int
    actual_frames: int

    @property
    def duration_seconds(self) -> float:
        """Başlığa değil, dosyada gerçekten bulunan kare sayısına göre süre."""
        return self.actual_frames / self.sample_rate if self.sample_rate > 0 else 0.0


def _data_chunk_span(path: Path) -> tuple[int, int] | None:
    """``data`` parçasının dosyadaki başlangıcını ve başlıkta beyan edilen boyutunu bulur."""
    with path.open("rb") as stream:
        head = stream.read(12)
        if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
            return None
        while True:
            chunk_head = stream.read(8)
            if len(chunk_head) < 8:
                return None
            size = struct.unpack("<I", chunk_head[4:])[0]
            if chunk_head[:4] == b"data":
                return stream.tell(), size
            stream.seek(size + (size & 1), os.SEEK_CUR)


@contextmanager
def open_wave_reader(path: Path) -> Iterator[wave.Wave_read]:
    """``wave.open`` okuyucusu; bozuk dosyada her zaman ``wave.Error`` yükseltir.

    Parça boyutu dosyanın sonunu aşan WAV'da standart modül çıplak
    ``RuntimeError`` verir; yakalanmasa tek bozuk ses dosyası sistem denetimini
    ve zil çalma iş parçacığını düşürürdü.
    """
    try:
        source = wave.open(str(path), "rb")
    except RuntimeError as exc:
        raise wave.Error("bozuk parça boyutu") from exc
    with source:
        yield source


def inspect_wave(path: Path) -> WaveInfo:
    """WAV başlığını okur ve gerçek veri boyutunu dosya boyutundan hesaplar.

    Çözümlenemeyen dosyada ``wave.Error``/``EOFError``/``OSError`` yükseltir.
    """
    with open_wave_reader(path) as source:
        channels = source.getnchannels()
        sample_width = source.getsampwidth()
        sample_rate = source.getframerate()
        header_frames = source.getnframes()
        compression = source.getcomptype()
    if compression != "NONE":
        raise wave.Error(f"unknown format: {compression}")
    block_align = channels * sample_width
    actual_frames = header_frames
    span = _data_chunk_span(path)
    if span is not None and block_align > 0:
        offset, declared = span
        available = max(0, min(declared, path.stat().st_size - offset))
        actual_frames = min(header_frames, available // block_align)
    return WaveInfo(channels, sample_width, sample_rate, header_frames, actual_frames)


def _format_duration(seconds: float) -> str:
    minutes, rest = divmod(int(round(seconds)), 60)
    return f"{minutes} dk {rest} sn" if minutes else f"{rest} sn"


def validate_wave(
    path: Path,
    *,
    strict: bool = True,
    max_duration_seconds: float | None = None,
) -> tuple[bool, str]:
    """Ses dosyasının kullanılabilir olup olmadığını Türkçe gerekçesiyle bildirir.

    ``strict=True`` (varsayılan; içe aktarma, ön denetim, paket denetimi):
    sıkıştırılmamış PCM, 16 bit, 1–2 kanal, 8–48 kHz, en çok
    ``MAX_WAVE_DURATION_SECONDS`` ve başlıktaki kare sayısı dosyadaki veriyle
    tutarlı olmalıdır (U8).

    ``strict=False`` (yalnız çalma anı): eski sürümlerden veri klasöründe
    kalmış 8/24/32 bit, sonu kırpılmış ya da 15 dakikadan uzun dosyalar
    önceden olduğu gibi çalınabilsin diye örnek genişliği, kanal, örnekleme
    hızı, başlık tutarlılığı ve azami süre aranmaz; yalnız dosyanın boş/bozuk
    olmadığı denetlenir. Çalma süresini ``PLAYBACK_TIMEOUT_CAP_SECONDS`` sınırlar.

    ``max_duration_seconds`` verilirse süre sınırı odur (ör. teneffüs müziği
    için ``MAX_MUSIC_DURATION_SECONDS``); sıkı olmayan kipte de uygulanır.
    """
    if not path.is_file():
        return False, "Ses dosyası bulunamadı."
    if not os.access(path, os.R_OK):
        return False, "Ses dosyası okunamıyor."
    try:
        info = inspect_wave(path)
    except wave.Error as exc:
        if str(exc).startswith("unknown format"):
            code = str(exc).partition(":")[2].strip() or "bilinmeyen"
            return False, (
                "Ses dosyası sıkıştırılmamış PCM WAV değil "
                f"(biçim kodu: {code}); yalnızca 16 bit PCM WAV desteklenir."
            )
        return False, f"Ses dosyası çözümlenemedi: {exc}"
    except (EOFError, OSError, struct.error) as exc:
        return False, f"Ses dosyası çözümlenemedi: {exc}"
    if info.header_frames <= 0 or info.sample_rate <= 0 or info.actual_frames <= 0:
        return False, "Ses dosyası boş veya bozuk."
    if strict:
        if info.sample_width != 2:
            return False, (
                f"Ses dosyası {info.sample_width * 8} bit; yalnızca 16 bit PCM WAV "
                "desteklenir. Dosyayı Sesler sayfasından yeniden yükleyin."
            )
        if info.channels not in (1, 2):
            return False, (
                f"Ses dosyası {info.channels} kanallı; yalnızca tek (mono) veya "
                "çift (stereo) kanal desteklenir."
            )
        if not MIN_WAVE_SAMPLE_RATE <= info.sample_rate <= MAX_WAVE_SAMPLE_RATE:
            return False, (
                f"Ses dosyasının örnekleme hızı {info.sample_rate} Hz; "
                f"{MIN_WAVE_SAMPLE_RATE}–{MAX_WAVE_SAMPLE_RATE} Hz arasında olmalıdır."
            )
        if info.actual_frames < info.header_frames:
            return False, (
                "Ses dosyası eksik veya başlığı bozuk: başlık "
                f"{info.header_frames} kare bildiriyor, dosyada {info.actual_frames} kare var."
            )
    limit = max_duration_seconds
    if limit is None and strict:
        limit = MAX_WAVE_DURATION_SECONDS
    if limit is not None and info.duration_seconds > limit:
        return False, (
            f"Ses dosyası çok uzun ({_format_duration(info.duration_seconds)}); "
            f"en çok {int(limit // 60)} dakika olabilir."
        )
    return True, "Ses dosyası kullanılabilir."


def convert_to_pcm16_wave(source: Path, target: Path) -> None:
    """Ses dosyasını (MP3/FLAC/OGG ya da 16 bit olmayan WAV) PCM16 WAV'a çevirir.

    Windows paketinde miniaudio, Linux paketinde ffmpeg bulunur; ikisi de
    yoksa ya da dönüştürme başarısızsa ``AudioError`` yükseltir. İki yol da
    aynı çıktıyı üretir: 44,1 kHz, çift kanal, 16 bit (miniaudio varsayılanı;
    ffmpeg yolunda ``-ar 44100 -ac 2``). Böylece 96 kHz ya da çok kanallı
    kaynak Pardus paketinde de sıkı denetimden geçer.
    """
    try:
        import miniaudio
    except ImportError:
        converter = shutil.which("ffmpeg")
        if not converter:
            raise AudioError(
                "Bu ses biçimini dönüştürmek için miniaudio veya ffmpeg kurulu değil."
            ) from None
        try:
            completed = subprocess.run(
                [
                    converter, "-nostdin", "-v", "error", "-y", "-i", str(source),
                    "-f", "wav", "-acodec", "pcm_s16le",
                    "-ar", "44100", "-ac", "2", str(target),
                ],
                capture_output=True,
                text=True,
                timeout=90,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise AudioError(f"ffmpeg çalıştırılamadı: {exc}") from exc
        if completed.returncode:
            raise AudioError(completed.stderr.strip() or "ffmpeg dönüştürme hatası")
        return
    try:
        decoded = miniaudio.decode_file(
            str(source), output_format=miniaudio.SampleFormat.SIGNED16
        )
        with wave.open(str(target), "wb") as output:
            output.setnchannels(decoded.nchannels)
            output.setsampwidth(2)
            output.setframerate(decoded.sample_rate)
            output.writeframes(decoded.samples.tobytes())
    except Exception as exc:
        raise AudioError(f"Ses çözümlenemedi: {exc}") from exc


def scale_pcm16(samples: array, factor: float) -> array:
    """PCM16 örnekleri sabit çarpanla ölçekler (arama tablosu ile).

    Saf Python döngüsünden birkaç kat hızlıdır; asıl kazanç yine de sonucun
    dosya/mtime/yüzde anahtarıyla önbelleğe alınmasından gelir (D5).
    """
    factor = max(0.0, min(1.0, float(factor)))
    table = [max(-32768, min(32767, int(value * factor))) for value in range(-32768, 32768)]
    return array("h", [table[value + 32768] for value in samples])


def playback_timeout_seconds(path: Path) -> float:
    """Çalma zaman aşımını dosyanın gerçek süresinden türetir.

    Kısa sabit bir tavan, uzun tören/ikaz kayıtlarını (ör. AFAD ~180 sn) ortadan
    keser; bu yüzden süre + pay kullanılır. Süre başlıktaki kare sayısından
    değil dosyadaki gerçek veri boyutundan hesaplanır ve her durumda
    ``PLAYBACK_TIMEOUT_CAP_SECONDS`` ile sınırlanır (U14); süre okunamazsa
    tavan döner.
    """
    try:
        info = inspect_wave(path)
    except (wave.Error, EOFError, OSError, struct.error):
        return PLAYBACK_TIMEOUT_CAP_SECONDS
    if info.sample_rate <= 0:
        return PLAYBACK_TIMEOUT_CAP_SECONDS
    return min(
        PLAYBACK_TIMEOUT_CAP_SECONDS,
        info.duration_seconds + PLAYBACK_TIMEOUT_MARGIN_SECONDS,
    )


class PlatformAudioBackend(AudioBackend):
    PIPEWIRE_DEFAULT = "PipeWire varsayılan çıkış"
    # paplay hem PulseAudio'da hem PipeWire'da çalışır. pw-play yalnız PipeWire
    # sunucusuyla ses verir; komutun kurulu olması sunucunun çalıştığı anlamına
    # gelmez (Pardus'ta ikisi yan yana kurulu olabilir). Biri açılamazsa
    # sıradaki denenir.
    LINUX_PLAYERS = ("paplay", "pw-play", "aplay")
    PLAYER_RETRY_SECONDS = 3.0

    def __init__(self) -> None:
        self.system = platform.system().lower()
        self._playback_state_lock = threading.Lock()
        self._stop_requested = threading.Event()
        self._active_windows_handle: ctypes.c_void_p | None = None
        self._active_process: subprocess.Popen[str] | None = None

    def prepare_playback(self) -> None:
        self._stop_requested.clear()

    def stop_playback(self) -> None:
        self._stop_requested.set()
        with self._playback_state_lock:
            handle = self._active_windows_handle
            process = self._active_process
        if handle:
            try:
                ctypes.WinDLL("winmm").waveOutReset(handle)
            except (AttributeError, OSError, ValueError):
                pass
        if process is not None and process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass

    def is_device_available(self, device_id: str) -> bool:
        devices = self.list_devices()
        if self.system == "windows":
            if not devices:
                return False
            try:
                device_index = self._windows_device_index(device_id, devices)
                return self._windows_device_can_open(device_index)
            except (AudioError, OSError):
                return False
        if device_id == "varsayilan":
            return bool(devices)
        requested = device_id.casefold().strip()
        return any(requested == item.casefold().strip() for item in devices)

    def list_devices(self) -> tuple[str, ...]:
        return self._windows_devices() if self.system == "windows" else self._linux_devices()

    @staticmethod
    def _windows_devices() -> tuple[str, ...]:
        if platform.system().lower() != "windows":
            return ()
        try:
            class WaveOutCaps(ctypes.Structure):
                _fields_ = [
                    ("wMid", wintypes.WORD),
                    ("wPid", wintypes.WORD),
                    ("vDriverVersion", wintypes.UINT),
                    ("szPname", wintypes.WCHAR * 32),
                    ("dwFormats", wintypes.DWORD),
                    ("wChannels", wintypes.WORD),
                    ("wReserved1", wintypes.WORD),
                    ("dwSupport", wintypes.DWORD),
                ]
            winmm = ctypes.WinDLL("winmm")
            count = int(winmm.waveOutGetNumDevs())
            names: list[str] = []
            for index in range(count):
                caps = WaveOutCaps()
                result = winmm.waveOutGetDevCapsW(index, ctypes.byref(caps), ctypes.sizeof(caps))
                if result == 0:
                    names.append(str(caps.szPname))
            return tuple(names)
        except (AttributeError, OSError, ValueError):
            return ()

    @staticmethod
    def _linux_devices() -> tuple[str, ...]:
        commands: list[list[str]] = []
        if shutil.which("pactl"):
            commands.append(["pactl", "list", "short", "sinks"])
        if shutil.which("aplay"):
            commands.append(["aplay", "-L"])
        for command in commands:
            try:
                result = subprocess.run(command, capture_output=True, text=True, timeout=5, check=False)
            except (OSError, subprocess.SubprocessError):
                continue
            if result.returncode == 0:
                names = []
                silent_only = False
                for line in result.stdout.splitlines():
                    stripped = line.strip()
                    if not stripped or stripped.startswith(("null", "sysdefault")):
                        continue
                    if command[0] == "aplay" and line[:1].isspace():
                        continue
                    name = stripped.split("\t")[1] if "\t" in stripped else stripped
                    if name == "auto_null":
                        # Ses kartı yokken ses sunucusunun açtığı "sahte çıkış":
                        # çalmış görünür ama duyulmaz. Aygıt sayılmaz ki sistem
                        # kontrolü uyarı versin.
                        silent_only = True
                        continue
                    names.append(name)
                if names:
                    return tuple(dict.fromkeys(names))
                if silent_only:
                    return ()
        if shutil.which("pw-play"):
            return (PlatformAudioBackend.PIPEWIRE_DEFAULT,)
        return ()

    @staticmethod
    def _windows_device_index(device_id: str, devices: tuple[str, ...]) -> int:
        if device_id == "varsayilan":
            return -1
        requested = device_id.casefold().strip()
        for index, name in enumerate(devices):
            if requested == name.casefold().strip():
                return index
        raise AudioError("Seçili Windows ses cihazı bulunamadı.")

    @staticmethod
    def _windows_device_can_open(device_index: int) -> bool:
        class WaveFormatEx(ctypes.Structure):
            _fields_ = [
                ("wFormatTag", wintypes.WORD),
                ("nChannels", wintypes.WORD),
                ("nSamplesPerSec", wintypes.DWORD),
                ("nAvgBytesPerSec", wintypes.DWORD),
                ("nBlockAlign", wintypes.WORD),
                ("wBitsPerSample", wintypes.WORD),
                ("cbSize", wintypes.WORD),
            ]

        audio_format = WaveFormatEx(1, 2, 44_100, 176_400, 4, 16, 0)
        unsigned_device_index = 0xFFFFFFFF if device_index < 0 else device_index
        winmm = ctypes.WinDLL("winmm")
        result = winmm.waveOutOpen(
            None,
            unsigned_device_index,
            ctypes.byref(audio_format),
            0,
            0,
            0x0001,
        )
        return result == 0

    def _play_windows_wave(self, path: Path, device_id: str) -> None:
        with open_wave_reader(path) as source:
            if source.getcomptype() != "NONE":
                raise AudioError("Yalnızca sıkıştırılmamış PCM WAV dosyaları desteklenir.")
            channels = source.getnchannels()
            sample_width = source.getsampwidth()
            sample_rate = source.getframerate()
            # Başlıktaki kare sayısına güvenilmez: yanıltıcı bir başlık hem dev
            # bir okuma isteğine hem de saatlerce süren zaman aşımına yol açar.
            block_align = max(1, channels * sample_width)
            available_frames = path.stat().st_size // block_align
            data = source.readframes(min(source.getnframes(), available_frames))
            frame_count = len(data) // block_align
        self._play_windows_pcm(
            data,
            device_id,
            channels,
            sample_width,
            sample_rate,
            frame_count,
        )

    def _play_windows_pcm(
        self,
        data: bytes,
        device_id: str,
        channels: int,
        sample_width: int,
        sample_rate: int,
        frame_count: int,
    ) -> None:
        if not data:
            raise AudioError("Ses dosyası boş.")

        class WaveFormatEx(ctypes.Structure):
            _fields_ = [
                ("wFormatTag", wintypes.WORD),
                ("nChannels", wintypes.WORD),
                ("nSamplesPerSec", wintypes.DWORD),
                ("nAvgBytesPerSec", wintypes.DWORD),
                ("nBlockAlign", wintypes.WORD),
                ("wBitsPerSample", wintypes.WORD),
                ("cbSize", wintypes.WORD),
            ]

        class WaveHeader(ctypes.Structure):
            pass

        WaveHeader._fields_ = [
            ("lpData", ctypes.c_void_p),
            ("dwBufferLength", wintypes.DWORD),
            ("dwBytesRecorded", wintypes.DWORD),
            ("dwUser", ctypes.c_size_t),
            ("dwFlags", wintypes.DWORD),
            ("dwLoops", wintypes.DWORD),
            ("lpNext", ctypes.POINTER(WaveHeader)),
            ("reserved", ctypes.c_size_t),
        ]

        block_align = channels * sample_width
        audio_format = WaveFormatEx(
            1,
            channels,
            sample_rate,
            sample_rate * block_align,
            block_align,
            sample_width * 8,
            0,
        )
        buffer = ctypes.create_string_buffer(data)
        header = WaveHeader(
            ctypes.cast(buffer, ctypes.c_void_p),
            len(data),
            0,
            0,
            0,
            0,
            None,
            0,
        )
        winmm = ctypes.WinDLL("winmm")
        handle = ctypes.c_void_p()
        device_index = self._windows_device_index(device_id, self._windows_devices())
        unsigned_device_index = 0xFFFFFFFF if device_index < 0 else device_index
        result = winmm.waveOutOpen(
            ctypes.byref(handle),
            unsigned_device_index,
            ctypes.byref(audio_format),
            0,
            0,
            0,
        )
        if result != 0:
            raise AudioError(f"Windows ses cihazı açılamadı (kod {result}).")
        with self._playback_state_lock:
            self._active_windows_handle = handle
        prepared = False
        try:
            if self._stop_requested.is_set():
                raise PlaybackStopped("Ses kullanıcı tarafından durduruldu.")
            result = winmm.waveOutPrepareHeader(
                handle, ctypes.byref(header), ctypes.sizeof(header)
            )
            if result != 0:
                raise AudioError(f"Ses arabelleği hazırlanamadı (kod {result}).")
            prepared = True
            result = winmm.waveOutWrite(
                handle, ctypes.byref(header), ctypes.sizeof(header)
            )
            if result != 0:
                raise AudioError(f"Ses başlatılamadı (kod {result}).")
            deadline = time_module.monotonic() + min(
                PLAYBACK_TIMEOUT_CAP_SECONDS, max(5.0, frame_count / sample_rate + 5.0)
            )
            while not header.dwFlags & 0x00000001:
                if self._stop_requested.is_set():
                    winmm.waveOutReset(handle)
                    raise PlaybackStopped("Ses kullanıcı tarafından durduruldu.")
                if time_module.monotonic() >= deadline:
                    winmm.waveOutReset(handle)
                    raise AudioError("Windows ses oynatma zaman aşımına uğradı.")
                time_module.sleep(0.01)
        finally:
            if prepared:
                winmm.waveOutUnprepareHeader(
                    handle, ctypes.byref(header), ctypes.sizeof(header)
                )
            winmm.waveOutClose(handle)
            with self._playback_state_lock:
                if self._active_windows_handle == handle:
                    self._active_windows_handle = None

    def play_file(self, path: Path, device_id: str) -> None:
        if not self.is_device_available(device_id):
            raise AudioError("Seçili ses cihazı erişilebilir değil.")
        # Çalma anı: eski sürümlerden kalan 16 bit dışı dosyalara hoşgörülü denetim.
        valid, message = validate_wave(path, strict=False)
        if not valid:
            raise AudioError(message)
        if self.system == "windows":
            self._play_windows_wave(path, device_id)
            return
        players = [name for name in self.LINUX_PLAYERS if shutil.which(name)]
        if not players:
            raise AudioError("Desteklenen Linux ses oynatıcısı bulunamadı.")
        failures: list[str] = []
        for player in players:
            started = time_module.monotonic()
            try:
                self._run_linux_player(player, path, device_id)
                return
            except PlaybackStopped:
                raise
            except (AudioError, OSError) as exc:
                failures.append(f"{player}: {exc}")
                if time_module.monotonic() - started > self.PLAYER_RETRY_SECONDS:
                    # Ses bir süre çaldıktan sonra kesildi; baştan çalmak
                    # aynı zili iki kez duyurur.
                    break
        raise AudioError("; ".join(failures))

    def _run_linux_player(self, player: str, path: Path, device_id: str) -> None:
        arguments = [player]
        if device_id not in ("varsayilan", self.PIPEWIRE_DEFAULT):
            if player == "pw-play":
                arguments.extend(("--target", device_id))
            elif player == "paplay":
                arguments.extend(("--device", device_id))
            else:
                arguments.extend(("-D", device_id))
        arguments.append(str(path))
        if self._stop_requested.is_set():
            raise PlaybackStopped("Ses kullanıcı tarafından durduruldu.")
        process = subprocess.Popen(arguments, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        with self._playback_state_lock:
            self._active_process = process
        try:
            deadline = time_module.monotonic() + playback_timeout_seconds(path)
            while process.poll() is None:
                if self._stop_requested.wait(0.05):
                    process.terminate()
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        process.kill()
                    raise PlaybackStopped("Ses kullanıcı tarafından durduruldu.")
                if time_module.monotonic() >= deadline:
                    process.kill()
                    raise AudioError("Ses oynatma zaman aşımına uğradı.")
            _, stderr = process.communicate()
            if self._stop_requested.is_set():
                # stop_playback süreci döngüden önce sonlandırmış olabilir; bu
                # bir oynatıcı hatası değildir, sıradaki oynatıcı denenmez.
                raise PlaybackStopped("Ses kullanıcı tarafından durduruldu.")
            if process.returncode:
                raise AudioError(stderr.strip() or "Ses oynatılamadı.")
        finally:
            with self._playback_state_lock:
                if self._active_process is process:
                    self._active_process = None

    def play_fallback_beep(self, device_id: str) -> None:
        if not self.is_device_available(device_id):
            raise AudioError("Yedek bip için kullanılabilir ses cihazı yok.")
        data = fallback_wave_bytes()
        if self.system == "windows":
            with wave.open(io.BytesIO(data), "rb") as source:
                self._play_windows_pcm(
                    source.readframes(source.getnframes()),
                    device_id,
                    source.getnchannels(),
                    source.getsampwidth(),
                    source.getframerate(),
                    source.getnframes(),
                )
            return
        handle, name = tempfile.mkstemp(suffix=".wav", prefix="okul-zili-yedek-")
        try:
            with os.fdopen(handle, "wb") as output:
                output.write(data)
            self.play_file(Path(name), device_id)
        finally:
            Path(name).unlink(missing_ok=True)


@dataclass(frozen=True, slots=True)
class PlaybackResult:
    success: bool
    used_fallback: bool
    message: str
    stopped: bool = False
    busy: bool = False
    # Bu sonucu üreten oynatmanın kuşak numarası; kilit alınamadıysa 0.
    token: int = 0


@dataclass(frozen=True, slots=True)
class PlaybackInfo:
    """O an çalan (ya da az önce kesilen) oynatmanın kimliği."""

    label: str
    source: str
    started_monotonic: float
    token: int


@dataclass(frozen=True, slots=True)
class StopResult:
    """``stop_with_info`` sonucu: bir şey kesildi mi ve kesilen neydi.

    ``playback`` yalnız kesilen oynatma ``play()`` ile başlatıldıysa doludur.
    """

    stopped: bool
    playback: PlaybackInfo | None = None

    def __bool__(self) -> bool:
        return self.stopped


_STOPPED_MESSAGE = "Ses kullanıcı tarafından durduruldu."


class PlaybackManager:
    """Tek kilit altında ses çalar; normal ses başarısızsa yedek bip dener.

    Ses düzeyi %100 değilse ölçeklenmiş PCM16 kopya, kaynak dosyanın yolu,
    değişiklik zamanı, boyutu ve yüzde anahtarıyla ``cache_dir`` altında bir
    kez üretilir ve sonraki çalmalarda yeniden kullanılır; ``prewarm_volume_cache``
    açılışta bu kopyaları arka planda hazırlar (D5).

    Her ``play()`` artan bir kuşak numarası (``token``) alır. Çalma kilidinin
    alınması, durdurma bayraklarının temizlenmesi ve arka ucun hazırlanması
    ``stop()`` ile aynı iç kilit altında tek adımda yapılır; böylece araya
    düşen durdurma kaybolmaz, eski bir oynatma için verilmiş durdurma da
    sonraki oynatmayı kesmez (U13).
    """

    def __init__(
        self,
        backend: AudioBackend,
        cache_dir: Path | None = None,
        monotonic: Callable[[], float] | None = None,
    ) -> None:
        self.backend = backend
        self.cache_dir = cache_dir or Path(tempfile.gettempdir()) / "okul-zili-seviye"
        self._lock = threading.Lock()
        self._stop_requested = threading.Event()
        self._cache_lock = threading.Lock()
        # Başlatma ile durdurmayı birbirine göre atomik kılan iç kilit. Arka uç
        # geri çağrısı aynı iş parçacığından yöneticiyi sorgulayabilsin diye RLock.
        self._state_lock = threading.RLock()
        self._monotonic = monotonic or time_module.monotonic
        self._generation = 0
        self._current: PlaybackInfo | None = None
        self._busy_since: float | None = None
        self._last_stopped: PlaybackInfo | None = None

    @property
    def busy(self) -> bool:
        return self._lock.locked()

    @property
    def busy_since(self) -> float | None:
        """Çalma kilidinin ``play()`` tarafından alındığı an (tekdüze saat); boştayken ``None``."""
        with self._state_lock:
            return self._busy_since

    def busy_seconds(self) -> float | None:
        """Çalma kilidinin kaç saniyedir ``play()`` elinde olduğu; boştayken ``None``.

        Süre yöneticinin kendi tekdüze saatiyle ölçülür; çağıran (zamanlayıcı)
        başka bir saat alanında çalışsa da "ne zamandır meşgul" bilgisini
        kendi saatine çevirebilir (U5).
        """
        with self._state_lock:
            if self._busy_since is None:
                return None
            return max(0.0, self._monotonic() - self._busy_since)

    @property
    def last_stopped(self) -> PlaybackInfo | None:
        """``stop()`` ile en son kesilen oynatma; hiç kesilmediyse ``None``."""
        with self._state_lock:
            return self._last_stopped

    def current(self) -> PlaybackInfo | None:
        """O an çalan oynatmanın bilgisi; çalan yoksa ``None``."""
        with self._state_lock:
            return self._current

    def stop(self, *, token: int | None = None) -> bool:
        """Etkin sesi keser; gerçekten bir oynatma varsa True döndürür.

        ``token`` verilirse yalnız o kuşak hâlâ çalıyorsa keser; neyin
        kesildiği ``stop_with_info`` ya da ``last_stopped`` ile öğrenilir.
        """
        return self.stop_with_info(token=token).stopped

    def stop_with_info(self, *, token: int | None = None) -> StopResult:
        """``stop`` gibi keser, ayrıca kesilen oynatmanın bilgisini döndürür."""
        with self._state_lock:
            if not self._lock.locked():
                return StopResult(False)
            current = self._current
            if token is not None and (current is None or current.token != token):
                return StopResult(False)
            self._stop_requested.set()
            if current is not None:
                self._last_stopped = current
            # Arka uç da kilit altında durdurulur: kilit dışında kalsaydı, bu
            # çağrı bir sonraki oynatmanın hazırlığından sonra gelip onu keserdi.
            self.backend.stop_playback()
            return StopResult(True, current)

    def _volume_cache_path(self, path: Path, volume: int) -> Path:
        stat = path.stat()
        key = hashlib.sha256(
            f"{path.resolve()}|{stat.st_mtime_ns}|{stat.st_size}|{volume}".encode("utf-8")
        ).hexdigest()[:16]
        return self.cache_dir / f"{path.stem}-yuzde-{volume}-{key}.wav"

    @staticmethod
    def _read_pcm16(path: Path) -> tuple[object, array]:
        with open_wave_reader(path) as source:
            if source.getcomptype() != "NONE" or source.getsampwidth() != 2:
                raise AudioError("Ses düzeyi ayarı yalnızca PCM16 WAV dosyalarında kullanılabilir.")
            parameters = source.getparams()
            block_align = max(1, source.getnchannels() * 2)
            # Yanıltıcı başlığa karşı okuma isteği dosya boyutuyla sınırlanır.
            frames = min(source.getnframes(), path.stat().st_size // block_align)
            data = source.readframes(frames)
        samples = array("h")
        samples.frombytes(data[: len(data) - len(data) % 2])
        return parameters, samples

    def _volume_adjusted_copy(self, path: Path, volume_percent: int) -> Path:
        volume = max(0, min(100, int(volume_percent)))
        cached = self._volume_cache_path(path, volume)
        with self._cache_lock:
            # Kopyayı PCM16 olarak kendimiz yazdık; sıkı denetim (hız/kanal/süre)
            # burada aranırsa 96 kHz ya da çok kanallı kaynağın kopyası hiç
            # "geçerli" sayılmaz ve her zilde yeniden ölçeklenirdi (D5).
            if cached.is_file() and validate_wave(cached, strict=False)[0]:
                # Kullanılan kopya yaşlanıp açılıştaki temizlikte silinmesin;
                # yoksa ayda bir ilk zil ölçekleme süresi kadar gecikirdi.
                try:
                    if time_module.time() - cached.stat().st_mtime > 86_400:
                        os.utime(cached)
                except OSError:
                    pass
                return cached
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            unique = uuid.uuid4().hex
            converted: Path | None = None
            temporary = cached.with_name(f".{cached.name}.{unique}.yeni")
            try:
                with open_wave_reader(path) as probe:
                    is_pcm16 = probe.getcomptype() == "NONE" and probe.getsampwidth() == 2
                if is_pcm16:
                    parameters, samples = self._read_pcm16(path)
                else:
                    # Eski sürümlerden kalan 8/24/32 bit dosya: yedek bipe düşmek
                    # yerine önce 16 bite çevrilir, sonra ölçeklenir (U8).
                    converted = cached.with_name(f".{cached.name}.{unique}.pcm16.wav")
                    try:
                        convert_to_pcm16_wave(path, converted)
                    except AudioError as exc:
                        raise AudioError(
                            "Ses 16 bit PCM değil ve ses düzeyi için dönüştürülemedi: "
                            f"{exc}"
                        ) from exc
                    parameters, samples = self._read_pcm16(converted)
                scaled = scale_pcm16(samples, volume / 100.0)
                with wave.open(str(temporary), "wb") as target:
                    target.setparams(parameters)
                    target.writeframes(scaled.tobytes())
                temporary.replace(cached)
            except Exception:
                temporary.unlink(missing_ok=True)
                raise
            finally:
                if converted is not None:
                    converted.unlink(missing_ok=True)
            return cached

    def prewarm_volume_cache(self, paths: Iterable[Path], volume_percent: int) -> int:
        """Ölçeklenmiş kopyaları önceden üretir; hazırlanan dosya sayısını döndürür.

        Hatalar yutulur: eksik/bozuk dosya çalma anında zaten yedek bip
        yoluna düşer. Eski önbellek girdileri bu vesileyle temizlenir.
        """
        if int(volume_percent) == 100:
            return 0
        prepared = 0
        for path in paths:
            try:
                if validate_wave(path, strict=False)[0]:
                    self._volume_adjusted_copy(path, volume_percent)
                    prepared += 1
            except (OSError, AudioError, wave.Error, EOFError, struct.error, ValueError):
                continue
        self.prune_volume_cache()
        return prepared

    def prune_volume_cache(self, max_age_days: int = VOLUME_CACHE_MAX_AGE_DAYS) -> None:
        try:
            if not self.cache_dir.is_dir():
                return
            cutoff = time_module.time() - max_age_days * 86_400
            for item in self.cache_dir.glob("*.wav"):
                try:
                    if item.stat().st_mtime < cutoff:
                        item.unlink()
                except OSError:
                    continue
        except OSError:
            return

    def play(
        self,
        path: Path,
        device_id: str,
        volume_percent: int = 100,
        *,
        label: str | None = None,
        source: str = "",
    ) -> PlaybackResult:
        """Sesi çalar; ``label``/``source`` "şu an çalan" bilgisini besler.

        ``source`` çağıranın türünü taşır (ör. ``"zamanli"``, ``"elle"``);
        ``label`` verilmezse dosya adı kullanılır.
        """
        with self._state_lock:
            if not self._lock.acquire(blocking=False):
                return PlaybackResult(
                    False, False, "Başka bir zil çalıyor; çift çalma engellendi.", busy=True
                )
            # Kilit alımı + bayrak temizliği + kuşak artışı + arka uç hazırlığı
            # stop() ile aynı kilit altında: araya durdurma giremez (U13).
            self._stop_requested.clear()
            self._generation += 1
            token = self._generation
            started = self._monotonic()
            self._busy_since = started
            self._current = PlaybackInfo(
                path.stem if label is None else str(label), str(source), started, token
            )
            prepare_error: Exception | None = None
            try:
                self.backend.prepare_playback()
            except Exception as exc:  # arka uç hatası yedek zincirine yönlendirilir
                prepare_error = exc
        try:
            result = self._play_locked(path, device_id, volume_percent, prepare_error)
        finally:
            with self._state_lock:
                self._current = None
                self._busy_since = None
                self._lock.release()
        return PlaybackResult(
            result.success, result.used_fallback, result.message, result.stopped, result.busy, token
        )

    def _was_stopped(self, error: BaseException | None = None) -> bool:
        return self._stop_requested.is_set() or isinstance(error, PlaybackStopped)

    def _device_available(self, device_id: str) -> bool:
        """Cihaz denetimi; arka uç istisnası "erişilemez" sayılır (U14)."""
        try:
            return bool(self.backend.is_device_available(device_id))
        except Exception:
            return False

    def _play_locked(
        self,
        path: Path,
        device_id: str,
        volume_percent: int,
        prepare_error: Exception | None,
    ) -> PlaybackResult:
        try:
            if prepare_error is not None:
                raise AudioError(f"Ses arka ucu hazırlanamadı: {prepare_error}")
            try:
                available = self.backend.is_device_available(device_id)
            except PlaybackStopped:
                raise
            except Exception as exc:
                raise AudioError(f"Ses cihazı denetlenemedi: {exc}") from exc
        except Exception as probe_error:
            # Hazırlık ya da cihaz denetimi istisnası dışarı kaçmaz; normal
            # ses hatası gibi yedek bip zincirine girer (U14).
            if self._was_stopped(probe_error):
                return PlaybackResult(True, False, _STOPPED_MESSAGE, True)
            return self._fallback_chain(device_id, probe_error)
        if not available:
            if device_id != "varsayilan" and self._device_available("varsayilan"):
                try:
                    self.backend.play_fallback_beep("varsayilan")
                except Exception as fallback_error:
                    if self._was_stopped(fallback_error):
                        return PlaybackResult(True, False, _STOPPED_MESSAGE, True)
                    return PlaybackResult(
                        False,
                        False,
                        "Seçili ses cihazı erişilebilir değil; varsayılan çıkışta "
                        f"yedek bip başarısız: {fallback_error}",
                    )
                return PlaybackResult(
                    True,
                    True,
                    "Seçili ses cihazı erişilebilir değil; yedek bip varsayılan çıkıştan çalındı.",
                )
            return PlaybackResult(
                False,
                False,
                "Seçili ses cihazı erişilebilir değil ve yedek bip için kullanılabilir çıkış yok.",
            )
        try:
            # Çalma anı denetimi hoşgörülüdür (bkz. validate_wave): 16 bit dışı
            # eski dosya %100 düzeyde önceki gibi doğrudan çalınır.
            valid, message = validate_wave(path, strict=False)
            if not valid:
                raise AudioError(message)
            playback_path = path
            if int(volume_percent) != 100:
                # Önbellekli kopya: ilk çalmada üretilir, sonra yeniden kullanılır.
                playback_path = self._volume_adjusted_copy(path, volume_percent)
            self.backend.play_file(playback_path, device_id)
            if self._stop_requested.is_set():
                return PlaybackResult(True, False, _STOPPED_MESSAGE, True)
            return PlaybackResult(True, False, "Ses çalındı.")
        except Exception as normal_error:
            if self._was_stopped(normal_error):
                return PlaybackResult(True, False, _STOPPED_MESSAGE, True)
            return self._fallback_chain(device_id, normal_error)

    def _fallback_chain(self, device_id: str, normal_error: Exception) -> PlaybackResult:
        """Yedek bipi önce seçili cihazda, olmazsa varsayılan çıkışta dener."""
        try:
            self.backend.play_fallback_beep(device_id)
        except Exception as fallback_error:
            if self._was_stopped(fallback_error):
                return PlaybackResult(True, False, _STOPPED_MESSAGE, True)
            # Cihaz çalma sırasında kaybolmuş olabilir; çalma öncesi
            # dalda olduğu gibi varsayılan çıkışta bir kez daha dene.
            if device_id != "varsayilan" and self._device_available("varsayilan"):
                try:
                    self.backend.play_fallback_beep("varsayilan")
                except Exception as default_error:
                    if self._was_stopped(default_error):
                        return PlaybackResult(True, False, _STOPPED_MESSAGE, True)
                    return PlaybackResult(
                        False,
                        False,
                        f"Normal ses başarısız: {normal_error}; yedek bip başarısız: "
                        f"{fallback_error}; varsayılan çıkışta yedek bip başarısız: {default_error}",
                    )
                return PlaybackResult(
                    True,
                    True,
                    "Normal ses başarısız; yedek bip varsayılan çıkıştan çalındı: "
                    f"{normal_error}",
                )
            return PlaybackResult(
                False,
                False,
                f"Normal ses başarısız: {normal_error}; yedek bip başarısız: {fallback_error}",
            )
        if self._stop_requested.is_set():
            return PlaybackResult(True, False, _STOPPED_MESSAGE, True)
        return PlaybackResult(
            True, True, f"Normal ses başarısız; yedek bip çalındı: {normal_error}"
        )
