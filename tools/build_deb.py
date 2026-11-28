from __future__ import annotations

import argparse
import hashlib
import io
from pathlib import Path
import sys
import tarfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from okul_zili import __version__ as VERSION


# Windows çalışma kopyasında CRLF'ye dönmüş olabilecek metin dosyaları pakete
# LF ile girer; aksi hâlde "#!/bin/sh\r" Pardus'ta çalışmaz, control dosyası
# dpkg tarafından okunamaz (8.1).
_TEXT_SUFFIXES = {".sh", ".py", ".desktop", ".service", ".md", ".txt"}
_TEXT_NAMES = {"control", "postinst", "prerm", "okul-zili", "LICENSE", "NOTICE"}


def _read_entry(source: Path) -> bytes:
    data = source.read_bytes()
    if source.suffix in _TEXT_SUFFIXES or source.name in _TEXT_NAMES:
        return data.replace(b"\r\n", b"\n")
    return data


def _tar_xz(entries: list[tuple[Path | None, str, int, bytes | None]]) -> bytes:
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:xz", format=tarfile.GNU_FORMAT) as archive:
        for source, name, mode, inline in entries:
            data = inline if inline is not None else _read_entry(source)  # type: ignore[arg-type]
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            info.mode = mode
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            info.mtime = int(time.time())
            archive.addfile(info, io.BytesIO(data))
    return output.getvalue()


def _ar_member(name: str, data: bytes) -> bytes:
    archive_name = (name + "/").ljust(16)
    header = (
        f"{archive_name}"
        f"{int(time.time()):<12}"
        f"{0:<6}"
        f"{0:<6}"
        f"{0o100644:<8o}"
        f"{len(data):<10}"
        "`\n"
    ).encode("ascii")
    return header + data + (b"\n" if len(data) % 2 else b"")


def collect_package_sources(package_root: Path) -> list[tuple[Path, str]]:
    """Paket ağacındaki tüm dosyaları (alt paketler ve veri dosyaları dahil) listeler.

    Dönen çiftler (kaynak dosya, paket köküne göre POSIX yolu) biçimindedir.
    build-deb.sh ağacı `cp -R` ile kopyalar; burada yalnız üst düzey `*.py`
    ya da yalnız `*.py` + `assets/` alınırsa alt paketler ve alt paketlere
    konan veri dosyaları .deb'e girmez, iki üretim yolu ayrışır (U11).
    Yalnız `__pycache__` dizinleri ve derlenmiş `*.pyc` / `*.pyo` dosyaları
    dışarıda kalır; her dosya tam bir kez listelenir.
    """
    collected: list[tuple[Path, str]] = []
    for source in package_root.rglob("*"):
        relative = source.relative_to(package_root)
        if "__pycache__" in relative.parts or source.suffix in (".pyc", ".pyo") or not source.is_file():
            continue
        collected.append((source, relative.as_posix()))
    collected.sort(key=lambda item: item[1])
    return collected


def package_data_entries(package_root: Path) -> list[tuple[Path | None, str, int, bytes | None]]:
    """okul_zili paket ağacının data.tar girişlerini üretir.

    Arşiv adı paket köküne göre GÖRELİ yoldan kurulur; yalnız dosya adı
    kullanılırsa alt paketlerin `__init__.py` dosyaları üst düzeydekini ezer.
    """
    return [
        (source, f"./usr/lib/python3/dist-packages/okul_zili/{relative}", 0o644, None)
        for source, relative in collect_package_sources(package_root)
    ]


def build(project_root: Path, output: Path) -> None:
    package_dir = project_root / "packaging" / "linux"
    control_entries: list[tuple[Path | None, str, int, bytes | None]] = [
        (package_dir / "control", "./control", 0o644, None),
        (package_dir / "postinst", "./postinst", 0o755, None),
        (package_dir / "prerm", "./prerm", 0o755, None),
    ]
    # Paket ağacı (modüller, alt paketler, assets/ ve diğer veri dosyaları)
    # tek yerden toplanır; ayrı bir assets döngüsü çift giriş üretirdi.
    data_entries: list[tuple[Path | None, str, int, bytes | None]] = list(
        package_data_entries(project_root / "src" / "okul_zili")
    )
    for source in sorted((project_root / "src" / "pystray").rglob("*.py")):
        relative = source.relative_to(project_root / "src")
        data_entries.append((source, f"./usr/lib/python3/dist-packages/{relative.as_posix()}", 0o644, None))
    # Pardus depolarında bulunmayan saf Python bağımlılıkları pakete gömülür
    # (bkz. vendor/README.md); customtkinter tema ve yazı tipi verileriyle
    # birlikte kopyalanır, bu yüzden yalnız .py dosyalarıyla sınırlanamaz.
    # Hedef, sistemin dist-packages dizini DEĞİL uygulamanın kendi vendor
    # dizinidir: Debian'ın python3-packaging paketiyle aynı dosya yolunu
    # sahiplenmek dpkg çatışması üretir (D10). Başlatıcı PYTHONPATH verir.
    for package in ("customtkinter", "darkdetect", "packaging"):
        for source in sorted(
            item
            for item in (project_root / "vendor" / package).rglob("*")
            if item.is_file() and "__pycache__" not in item.parts
        ):
            relative = source.relative_to(project_root / "vendor")
            data_entries.append((source, f"./usr/lib/okul-zili/vendor/{relative.as_posix()}", 0o644, None))
    data_entries.extend(
        [
            (package_dir / "okul-zili", "./usr/bin/okul-zili", 0o755, None),
            (package_dir / "okul-zili.desktop", "./usr/share/applications/okul-zili.desktop", 0o644, None),
            (project_root / "assets" / "branding" / "okul-zili-256.png", "./usr/share/icons/hicolor/256x256/apps/okul-zili.png", 0o644, None),
            (package_dir / "okul-zili-autostart.desktop", "./etc/xdg/autostart/okul-zili.desktop", 0o644, None),
            (package_dir / "okul-zili.service", "./usr/lib/systemd/user/okul-zili.service", 0o644, None),
        ]
    )
    for document in (
        "README.md",
        "KURULUM.md",
        "DONANIM.md",
        "KULLANIM.md",
        "SORUN-GIDERME.md",
        "SES-KAYNAKLARI.md",
        "MIMARI.md",
        "SURUM-NOTLARI.md",
        "BAGIMLILIKLAR.md",
        "GEREKSINIM-IZLENEBILIRLIK.md",
        "SAHA-KABUL.md",
        "LICENSE",
        "NOTICE",
    ):
        data_entries.append((project_root / document, f"./usr/share/doc/okul-zili/{document}", 0o644, None))
    for license_file in sorted((project_root / "THIRD_PARTY_LICENSES").glob("*")):
        data_entries.append((license_file, f"./usr/share/doc/okul-zili/THIRD_PARTY_LICENSES/{license_file.name}", 0o644, None))
    data_entries.extend(
        [
            (project_root / "tools" / "verify-linux-install.sh", "./usr/share/okul-zili/tools/verify-linux-install.sh", 0o755, None),
            (project_root / "tools" / "analyze_pilot_log.py", "./usr/share/okul-zili/tools/analyze_pilot_log.py", 0o755, None),
        ]
    )

    # Aynı üye iki kez yazılırsa tar ve md5sums çift satır taşır; paket
    # üretilmeden durulur.
    seen: set[str] = set()
    duplicates: list[str] = []
    for _source, name, _mode, _inline in data_entries:
        if name in seen:
            duplicates.append(name)
        seen.add(name)
    if duplicates:
        raise ValueError("Pakette yinelenen dosya yolu: " + ", ".join(sorted(set(duplicates))))

    # dpkg araçlarının beklediği md5sums ve Installed-Size alanları (8.1).
    md5_lines: list[str] = []
    installed_bytes = 0
    for source, name, _mode, inline in data_entries:
        data = inline if inline is not None else _read_entry(source)  # type: ignore[arg-type]
        installed_bytes += len(data)
        md5_lines.append(f"{hashlib.md5(data).hexdigest()}  {name[2:]}\n")
    control_text = _read_entry(package_dir / "control").decode("utf-8").rstrip("\n")
    control_text += f"\nInstalled-Size: {max(1, (installed_bytes + 1023) // 1024)}\n"
    control_entries[0] = (None, "./control", 0o644, control_text.encode("utf-8"))
    control_entries.append((None, "./md5sums", 0o644, "".join(md5_lines).encode("utf-8")))

    control_archive = _tar_xz(control_entries)
    data_archive = _tar_xz(data_entries)
    payload = b"!<arch>\n"
    payload += _ar_member("debian-binary", b"2.0\n")
    payload += _ar_member("control.tar.xz", control_archive)
    payload += _ar_member("data.tar.xz", data_archive)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")
    temporary.write_bytes(payload)
    temporary.replace(output)


def main() -> int:
    parser = argparse.ArgumentParser(description="Okul Zili Debian paketi üretir.")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    project_root = Path(__file__).resolve().parents[1]
    output = args.output or project_root / "dist" / f"okul-zili_{VERSION}_all.deb"
    build(project_root, output)
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
