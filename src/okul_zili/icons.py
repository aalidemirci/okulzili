"""Uygulama içinde çizilen çizgi simgeler.

Simgeler yazı tipinden değil Pillow ile üretilir: karakter simgeleri (◷, ▦, ☾)
Windows ve Linux'ta farklı yazı tiplerine düşüp farklı genişlikte görünüyordu;
renkli emojiye düşen karakter ise eski libXft'te uygulamayı kapatabiliyordu.
Her simge 24×24 birimlik bir ızgarada tanımlıdır ve dört kat büyük çizilip
küçültülür. ``CTkImage`` açık/koyu renk çiftini ve ekran ölçeğini kendisi işler.
"""

from __future__ import annotations

import math
import tkinter as tk

from PIL import Image, ImageDraw

from .toolkit import ctk


Shape = tuple[object, ...]

# ("line", (x, y), …)      yuvarlak uçlu çizgi
# ("circle", x, y, r)       içi boş daire
# ("dot", x, y, r)          dolu daire
# ("box", x0, y0, x1, y1, r) içi boş yuvarlak köşeli dikdörtgen
# ("solid", x0, y0, x1, y1, r) dolu yuvarlak köşeli dikdörtgen
# ("arc", x, y, r, başlangıç°, bitiş°)
# ("poly", (x, y), …)       dolu çokgen
ICONS: dict[str, tuple[Shape, ...]] = {
    "pano": (("box", 3.5, 3.5, 10.5, 12, 1.6), ("box", 13.5, 3.5, 20.5, 8, 1.6), ("box", 13.5, 11, 20.5, 20.5, 1.6), ("box", 3.5, 15, 10.5, 20.5, 1.6)),
    "saat": (("circle", 12, 12, 8.8), ("line", (12, 6.8), (12, 12), (15.6, 14))),
    "takvim": (("box", 3.5, 5, 20.5, 20.5, 2.4), ("line", (3.5, 10), (20.5, 10)), ("line", (8, 3), (8, 6.6)), ("line", (16, 3), (16, 6.6)), ("dot", 8, 14, 1.1), ("dot", 12, 14, 1.1), ("dot", 16, 14, 1.1)),
    "bayrak": (("line", (5.5, 21), (5.5, 3.5)), ("line", (5.5, 4.5), (18.5, 4.5), (15.5, 9), (18.5, 13.5), (5.5, 13.5))),
    "hoparlor": (("line", (4, 9.5), (4, 14.5), (7.5, 14.5), (12, 18.5), (12, 5.5), (7.5, 9.5), (4, 9.5)), ("arc", 12, 12, 4.6, -45, 45), ("arc", 12, 12, 8.4, -45, 45)),
    "sessiz": (("line", (4, 9.5), (4, 14.5), (7.5, 14.5), (12, 18.5), (12, 5.5), (7.5, 9.5), (4, 9.5)), ("line", (15.8, 9.6), (20.6, 14.4)), ("line", (20.6, 9.6), (15.8, 14.4))),
    "nabiz": (("line", (2.8, 12.5), (7, 12.5), (9.8, 5), (14, 19), (16.6, 12.5), (21.2, 12.5)),),
    "liste": (("line", (8.5, 6), (20.5, 6)), ("line", (8.5, 12), (20.5, 12)), ("line", (8.5, 18), (20.5, 18)), ("dot", 4.4, 6, 1.3), ("dot", 4.4, 12, 1.3), ("dot", 4.4, 18, 1.3)),
    "bilgi": (("circle", 12, 12, 8.8), ("line", (12, 11), (12, 16.4)), ("dot", 12, 7.7, 1.2)),
    "ay": (("arc", 12, 12, 8.8, 20, 255), ("arc", 17.4, 7.2, 7.4, 62, 209)),
    "gunes": (("circle", 12, 12, 4.2), *(("line", (12 + 7 * math.cos(a), 12 + 7 * math.sin(a)), (12 + 9.2 * math.cos(a), 12 + 9.2 * math.sin(a))) for a in (index * math.pi / 4 for index in range(8)))),
    "kilit": (("box", 5, 10.5, 19, 20.5, 2.4), ("line", (8, 10.5), (8, 7.8)), ("line", (16, 10.5), (16, 7.8)), ("arc", 12, 7.8, 4, 180, 360), ("dot", 12, 15.4, 1.4)),
    "giris": (("circle", 8.2, 15.8, 4.4), ("line", (11.4, 12.6), (20, 4)), ("line", (16.6, 7.4), (19.4, 10.2))),
    "ayar": (("line", (3.5, 7), (12, 7)), ("line", (17, 7), (20.5, 7)), ("circle", 14.5, 7, 2.4), ("line", (3.5, 17), (7, 17)), ("line", (12, 17), (20.5, 17)), ("circle", 9.5, 17, 2.4)),
    "dur": (("solid", 6, 6, 18, 18, 2),),
    "zil": (("line", (5, 17), (6.6, 14.6), (6.6, 10.4)), ("arc", 12, 10.4, 5.4, 180, 360), ("line", (17.4, 10.4), (17.4, 14.6), (19, 17), (5, 17)), ("arc", 12, 18.2, 2.4, 20, 160), ("line", (12, 3), (12, 5))),
    "duraklat": (("solid", 6.5, 5, 10, 19, 1.2), ("solid", 14, 5, 17.5, 19, 1.2)),
    "oynat": (("poly", (7.5, 4.8), (19.2, 12), (7.5, 19.2)),),
    "ertele": (("circle", 11, 13, 7.6), ("line", (11, 8.8), (11, 13), (14, 14.6)), ("line", (16.4, 3.6), (20.8, 3.6), (16.4, 8), (20.8, 8))),
    "uyari": (("line", (12, 3.8), (21, 19.6), (3, 19.6), (12, 3.8)), ("line", (12, 10), (12, 14)), ("dot", 12, 16.8, 1.1)),
    "tamam": (("circle", 12, 12, 8.8), ("line", (8, 12.4), (11, 15.2), (16.2, 9.2))),
    "yenile": (("arc", 12, 12, 7.8, -20, 250), ("line", (19.8, 4.6), (19.6, 9.4), (14.8, 9.2))),
    "arti": (("line", (12, 5), (12, 19)), ("line", (5, 12), (19, 12))),
    "profil": (("circle", 12, 8.2, 4), ("arc", 12, 21, 7.6, 190, 350)),
    "arsiv": (("box", 3.5, 4.5, 20.5, 9, 1.4), ("line", (5, 9), (5, 19.5), (19, 19.5), (19, 9)), ("line", (10, 13), (14, 13))),
    "ag": (("circle", 12, 12, 8.8), ("line", (3.2, 12), (20.8, 12)), ("arc", 5.2, 12, 11, -52, 52), ("arc", 18.8, 12, 11, 128, 232)),
    "disari": (("line", (12, 15), (12, 3.6)), ("line", (7.6, 8), (12, 3.6), (16.4, 8)), ("line", (4.5, 14), (4.5, 20), (19.5, 20), (19.5, 14))),
}

_SUPERSAMPLE = 4
_cache: dict[tuple[object, ...], ctk.CTkImage] = {}


def draw_icon(name: str, pixels: int, color: str, stroke: float = 1.8) -> Image.Image:
    """Simgeyi saydam zeminde ``pixels`` kenarlı RGBA görüntü olarak çizer."""
    side = pixels * _SUPERSAMPLE
    unit = side / 24
    image = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    width = max(1, round(stroke * unit))
    half = width / 2

    def dot(x: float, y: float, radius: float) -> None:
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=color)

    def ring(x: float, y: float, radius: float, start: float, end: float) -> None:
        outer = radius + half
        draw.arc((x - outer, y - outer, x + outer, y + outer), start, end, fill=color, width=width)

    for kind, *values in ICONS[name]:
        if kind == "line":
            points = [(x * unit, y * unit) for x, y in values]  # type: ignore[misc]
            draw.line(points, fill=color, width=width, joint="curve")
            for x, y in points:
                dot(x, y, half)
        elif kind == "poly":
            points = [(x * unit, y * unit) for x, y in values]  # type: ignore[misc]
            draw.polygon(points, fill=color)
            draw.line([*points, points[0]], fill=color, width=width, joint="curve")
            for x, y in points:
                dot(x, y, half)
        elif kind == "dot":
            x, y, radius = (float(value) * unit for value in values)  # type: ignore[arg-type]
            dot(x, y, radius)
        elif kind == "circle":
            x, y, radius = (float(value) * unit for value in values)  # type: ignore[arg-type]
            ring(x, y, radius, 0, 360)
        elif kind == "arc":
            x, y, radius = (float(value) * unit for value in values[:3])  # type: ignore[arg-type]
            start, end = float(values[3]), float(values[4])  # type: ignore[arg-type]
            ring(x, y, radius, start, end)
            for angle in (math.radians(start), math.radians(end)):
                dot(x + radius * math.cos(angle), y + radius * math.sin(angle), half)
        else:
            x0, y0, x1, y1, radius = (float(value) * unit for value in values)  # type: ignore[arg-type]
            if kind == "solid":
                draw.rounded_rectangle((x0, y0, x1, y1), radius, fill=color)
            else:
                draw.rounded_rectangle((x0 - half, y0 - half, x1 + half, y1 + half), radius + half, outline=color, width=width)
    return image.resize((pixels, pixels), Image.LANCZOS)


def icon(name: str, color: str | tuple[str, str], size: int = 18, stroke: float = 1.8) -> ctk.CTkImage:
    """Önbellekli ``CTkImage``; yüksek ekran ölçeğinde net kalsın diye 3× üretilir."""
    # Tk görüntüsü ait olduğu pencereyle birlikte yok olur; aynı süreçte ikinci
    # bir ana pencere kurulursa (öz-testler) eski görüntü kullanılmamalıdır.
    key = (str(id(getattr(tk, "_default_root", None))), name, size, color, stroke)
    cached = _cache.get(key)
    if cached is None:
        light, dark = (color, color) if isinstance(color, str) else color
        cached = ctk.CTkImage(
            light_image=draw_icon(name, size * 3, light, stroke),
            dark_image=draw_icon(name, size * 3, dark, stroke),
            size=(size, size),
        )
        _cache[key] = cached
    return cached
