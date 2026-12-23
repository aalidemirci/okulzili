from __future__ import annotations

from datetime import datetime
import hashlib
import hmac
import json
from pathlib import Path, PurePosixPath
import shutil
import tempfile
from typing import Callable
import zipfile
import zlib

from .audit_trail import FILE_NAME as AUDIT_TRAIL_FILE_NAME
from .config import ConfigError, ensure_current_schema
from .defaults import with_default_sounds
from .domain import SchoolConfig
from .remote_access import FILE_NAME as REMOTE_ACCESS_FILE_NAME


class BackupError(RuntimeError):
    pass


# Açılan yedeğin toplam boyut sınırı: sıkıştırma bombası ya da yanlış dosya
# arayüz iş parçacığını MemoryError ile düşürmesin (8.8).
MAX_BUNDLE_BYTES = 512 * 1024 * 1024


def _is_panel_settings_path(relative: str) -> bool:
    """Yol, panel ayar dosyasını (``uzak-erisim.json``) ya da türevini gösteriyor mu.

    Panel ayarı ve parola özeti paylaşım yedeğine girmez, geri yüklemeyle de
    değişmez (Faz 10.4): yedek başka okula taşınır ve elle hazırlanmış bir
    yedek paneli açıp parolasını değiştirebilirdi. Karşılaştırma harf
    duyarsızdır ve ad önekine bakar; böylece Windows'un aynı dosyaya çözdüğü
    sondaki nokta/boşluk ile ``.bozuk-``/``.tmp`` türevleri de kapsanır.
    """
    prefix = REMOTE_ACCESS_FILE_NAME.casefold()
    parts = PurePosixPath(relative.replace("\\", "/")).parts
    return any(part.strip().casefold().startswith(prefix) for part in parts)


def _is_audit_trail_path(relative: str) -> bool:
    """Yol, denetim izi dosyasını (``denetim-izi.jsonl``) ya da bir kuşağını gösteriyor mu.

    Denetim izi paylaşım yedeğine girmez, geri yüklemeyle de değişmez
    (Faz 11.6): yedek başka okula taşınır ve elle hazırlanmış bir yedek
    "kim, ne yaptı" kaydını silebilir ya da uydurma kayıtla değiştirebilirdi.
    Panel ayar dosyasıyla aynı yaklaşım: harf duyarsız ad öneki; döndürülen
    kuşaklar (``.1``, ``.2``) ve sondaki nokta/boşluk yazımları da kapsanır.
    """
    prefix = AUDIT_TRAIL_FILE_NAME.casefold()
    parts = PurePosixPath(relative.replace("\\", "/")).parts
    return any(part.strip().casefold().startswith(prefix) for part in parts)


def _is_protected_path(relative: str) -> bool:
    return _is_panel_settings_path(relative) or _is_audit_trail_path(relative)


# Yedekle taşınabilen tek dosya türü: veri dizinindeki ``sesler/<ad>.wav``.
# Uygulamanın kendisi sesleri yalnız bu biçimde yazar (paket sesleri, içe
# aktarılan ve MEB'den indirilen sesler; bkz. defaults.DEFAULT_SOUNDS ve
# app.py ses içe aktarma). Beyaz liste, kara listenin aksine gelecekte
# eklenecek durum dosyalarını (PIN özetleri, giriş sayaçları…) da kendiliğinden
# dışarıda bırakır (5b).
SOUND_DIR_NAME = "sesler"
SOUND_SUFFIX = ".wav"
NON_SOUND_MESSAGE = "Yedekte ses dışı dosya bulundu; yedek geri yüklenmedi."


def _is_restorable_sound_path(relative: str) -> bool:
    """Veri dizinine göre yol yapısal olarak geçerli bir ses dosyası mı.

    Yalnız tek düzeyli ``sesler/<ad>.wav`` kabul edilir (uzantı harf
    duyarsız, ``sesler`` dizini birebir); panel ayarı ve denetim izi
    korumaları da ayrıca geçilmelidir.
    """
    normalized = relative.replace("\\", "/")
    if ":" in normalized:
        return False
    path = PurePosixPath(normalized)
    if path.is_absolute() or len(path.parts) != 2:
        return False
    folder, name = path.parts
    if folder != SOUND_DIR_NAME:
        return False
    if not name.casefold().endswith(SOUND_SUFFIX) or not name[: -len(SOUND_SUFFIX)].strip(" ."):
        return False
    return not _is_protected_path(normalized)


def _is_same_file(first: Path, second: Path) -> bool:
    try:
        return first.exists() and second.exists() and first.samefile(second)
    except OSError:
        return False


def _protected_files(data_dir: Path) -> list[Path]:
    """Veri dizininde yedekle taşınmayan dosyalar: panel ayarı ve denetim izi kuşakları."""
    found = [data_dir / REMOTE_ACCESS_FILE_NAME, data_dir / AUDIT_TRAIL_FILE_NAME]
    try:
        found.extend(
            item for item in data_dir.iterdir() if _is_audit_trail_path(item.name)
        )
    except OSError:
        pass
    return found


def _resolves_to_protected_file(path: Path, data_dir: Path) -> bool:
    return any(_is_same_file(path, protected) for protected in _protected_files(data_dir))


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def export_bundle(config: SchoolConfig, data_dir: Path, destination: Path) -> None:
    files: dict[str, bytes] = {
        "ayarlar.json": (json.dumps(config.to_dict(), ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    }
    for relative in sorted(set(config.sounds.values())):
        path = data_dir / relative
        if (
            not _is_restorable_sound_path(relative)
            or _resolves_to_protected_file(path, data_dir)
        ):
            # Ses listesi (elle düzenlenmiş ayar) panel dosyasını, denetim
            # izini ya da profiller.json gibi bir durum dosyasını gösterse
            # bile parola/PIN özetleri ve denetim kayıtları yedeğe girmez;
            # geri yüklemenin kabul etmeyeceği yol yedeğe de konmaz (5b).
            continue
        if path.is_file():
            archive_name = PurePosixPath("dosyalar") / PurePosixPath(
                relative.replace("\\", "/")
            )
            files[str(archive_name)] = path.read_bytes()
    total_size = sum(len(data) for data in files.values())
    if total_size > MAX_BUNDLE_BYTES:
        # Geri yüklemenin reddedeceği yedek hiç oluşturulmaz.
        raise BackupError(
            f"Ses dosyaları yedek için çok büyük ({total_size // (1024 * 1024)} MB); "
            f"üst sınır {MAX_BUNDLE_BYTES // (1024 * 1024)} MB. Kullanmadığınız uzun kayıtları "
            "“Sesler ve sirenler” sayfasından varsayılana döndürüp yeniden deneyin."
        )
    manifest = {
        "format": 1,
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "files": {name: _digest(data) for name, data in sorted(files.items())},
    }
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, data in files.items():
                archive.writestr(name, data)
            archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
        temporary.replace(destination)
    except (OSError, zipfile.BadZipFile) as exc:
        temporary.unlink(missing_ok=True)
        raise BackupError(f"Yedek oluşturulamadı: {exc}") from exc


def import_bundle(
    source: Path,
    data_dir: Path,
    commit: Callable[[SchoolConfig], None] | None = None,
) -> SchoolConfig:
    """Yedeği doğrular ve veri dizinine uygular.

    ``commit`` verilirse (ör. ``ConfigRepository.save``) ses dosyaları
    değiştirildikten sonra çağrılır; başarısız olursa değiştirilen dosyalar
    anlık kopyadan geri alınır ve ``BackupError`` yükseltilir. Böylece
    "sesler yeni, ayar eski" tutarsız durumu oluşmaz (8.8).
    """
    try:
        with zipfile.ZipFile(source, "r") as archive:
            names = archive.namelist()
            total_size = sum(info.file_size for info in archive.infolist())
            if total_size > MAX_BUNDLE_BYTES:
                raise BackupError(
                    f"Yedek çok büyük ({total_size // (1024 * 1024)} MB); "
                    f"üst sınır {MAX_BUNDLE_BYTES // (1024 * 1024)} MB."
                )
            for name in names:
                # Windows'ta joinpath ters bölüyü ayraç sayar; Python dışı bir
                # araçla üretilmiş arşivlerde dizin kaçışına izin vermemek için
                # ters bölü ve sürücü ayracı içeren adlar tümüyle reddedilir.
                if "\\" in name or ":" in name:
                    raise BackupError("Yedekte güvenli olmayan dosya yolu bulundu.")
                path = PurePosixPath(name)
                if path.is_absolute() or ".." in path.parts:
                    raise BackupError("Yedekte güvenli olmayan dosya yolu bulundu.")
                if _is_panel_settings_path(name):
                    raise BackupError(
                        "Yedekte panel ayar dosyası bulundu; bu dosya yedekle taşınmaz. "
                        "Yedek geri yüklenmedi."
                    )
                if _is_audit_trail_path(name):
                    raise BackupError(
                        "Yedekte denetim izi dosyası bulundu; bu dosya yedekle taşınmaz. "
                        "Yedek geri yüklenmedi."
                    )
                if path.parts and path.parts[0] == "dosyalar":
                    # Başka araçla sıkıştırılmış yedekteki boş dizin girdileri
                    # yazılmaz; yalnız ses dizininin kendisine izin verilir.
                    if name.endswith("/") and path.parts in (
                        ("dosyalar",),
                        ("dosyalar", SOUND_DIR_NAME),
                    ):
                        continue
                    if not _is_restorable_sound_path("/".join(path.parts[1:])):
                        raise BackupError(NON_SOUND_MESSAGE)
            manifest = json.loads(archive.read("manifest.json"))
            if int(manifest.get("format", 0)) != 1:
                raise BackupError("Desteklenmeyen yedek biçimi.")
            expected: dict[str, str] = manifest.get("files", {})
            contents: dict[str, bytes] = {}
            for name, digest in expected.items():
                data = archive.read(name)
                if not isinstance(digest, str) or not hmac.compare_digest(_digest(data), digest):
                    raise BackupError(f"Yedek bütünlük kontrolü başarısız: {name}")
                contents[name] = data
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, zlib.error, zipfile.BadZipFile) as exc:
        # RuntimeError: parola korumalı arşiv; zlib.error: bozuk sıkıştırma.
        if isinstance(exc, BackupError):
            raise
        raise BackupError(f"Yedek okunamadı: {exc}") from exc

    try:
        raw = json.loads(contents["ayarlar.json"].decode("utf-8"))
        config = with_default_sounds(SchoolConfig.from_dict(ensure_current_schema(raw)))
    except (KeyError, UnicodeError, ValueError, TypeError, AttributeError, AssertionError, ConfigError) as exc:
        raise BackupError(f"Yedekteki yapılandırma geçersiz: {exc}") from exc
    errors = config.validate()
    if errors:
        raise BackupError("; ".join(errors))

    data_dir.mkdir(parents=True, exist_ok=True)
    with (
        tempfile.TemporaryDirectory(dir=data_dir, prefix="yedek-al-") as temporary_name,
        tempfile.TemporaryDirectory(dir=data_dir, prefix="yedek-eski-") as snapshot_name,
    ):
        staging = Path(temporary_name)
        snapshot = Path(snapshot_name)
        for name, data in contents.items():
            archive_path = PurePosixPath(name)
            if (
                name == "ayarlar.json"
                or not archive_path.parts
                or archive_path.parts[0] != "dosyalar"
            ):
                continue
            # İkinci kez denetlenir: bildirimde adı geçen her dosya, veri
            # dizinine dokunulmadan önce ses beyaz listesinden geçmelidir.
            if not _is_restorable_sound_path("/".join(archive_path.parts[1:])):
                raise BackupError(NON_SOUND_MESSAGE)
            destination = staging.joinpath(*archive_path.parts[1:])
            # Ad denetimlerine ek savunma katmanı: hedef, geçici dizinin
            # dışına hiçbir koşulda çözülmemelidir.
            if not destination.resolve().is_relative_to(staging.resolve()):
                raise BackupError("Yedekte güvenli olmayan dosya yolu bulundu.")
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)
        replaced: list[tuple[Path, Path | None]] = []
        try:
            for path in sorted(item for item in staging.rglob("*") if item.is_file()):
                relative = path.relative_to(staging)
                destination = data_dir / relative
                # Ad denetimini aşan bir yazım (ör. kısa 8.3 adı) yine de panel
                # ayar dosyasına ya da denetim izine çözülüyorsa geri yükleme durur.
                if _resolves_to_protected_file(destination, data_dir):
                    raise BackupError("Yedekte güvenli olmayan dosya yolu bulundu.")
                destination.parent.mkdir(parents=True, exist_ok=True)
                previous: Path | None = None
                if destination.exists():
                    previous = snapshot / relative
                    previous.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(destination, previous)
                path.replace(destination)
                replaced.append((destination, previous))
            if commit is not None:
                commit(config)
        except Exception as exc:
            for destination, previous in reversed(replaced):
                try:
                    if previous is not None:
                        shutil.copy2(previous, destination)
                    else:
                        destination.unlink(missing_ok=True)
                except OSError:
                    continue
            if isinstance(exc, BackupError):
                raise
            raise BackupError(
                f"Geri yükleme tamamlanamadı; önceki dosyalar geri alındı. Neden: {exc}"
            ) from exc
    return config
