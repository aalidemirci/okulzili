"""customtkinter'ın tek giriş noktası: ``from .toolkit import ctk``.

customtkinter Linux'ta her içe aktarmada yazı tiplerini ``~/.fonts`` altına
``shutil.copy`` ile yeniden yazar. Kopyalama hedefi önce sıfır bayta indirir; o
dosyayı belleğe eşlemiş, çalışan bir Okul Zili varsa süreç "Bus error" ile
çöker. Tepsideki programın simgesine ikinci kez tıklamak bunun için yeterlidir.
Gömülü kopyaya dokunulmaz: içe aktarma süresince kopyalama güvenlisiyle
değiştirilir.
"""

from __future__ import annotations

import filecmp
import os
from pathlib import Path
import shutil
import sys
import tempfile


def install_font(source: str, target_directory: str) -> str:
    """Yazı tipini yalnız eksik ya da farklıysa ve tek adımda (``os.replace``) yazar.

    Eski dosyayı kullanan süreçler, adı değişse de eski içeriği okumayı sürdürür.
    """
    target = Path(target_directory) / Path(source).name
    try:
        if filecmp.cmp(source, target, shallow=False):
            return str(target)
    except OSError:
        pass
    handle, temporary = tempfile.mkstemp(prefix=".okul-zili-", dir=target.parent)
    os.close(handle)
    try:
        shutil.copyfile(source, temporary)
        os.chmod(temporary, 0o644)
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return str(target)


_original_copy = shutil.copy
if sys.platform.startswith("linux"):
    shutil.copy = install_font  # type: ignore[assignment]
try:
    import customtkinter as ctk
finally:
    shutil.copy = _original_copy

__all__ = ["ctk", "install_font"]
