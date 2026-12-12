"""Gorev cubugu (bildirim alani) simgesi: pystray + Pillow."""
from __future__ import annotations

from PIL import Image, ImageDraw, ImageFont

COLORS = {"green": (61, 220, 132), "amber": (255, 179, 64), "red": (255, 93, 108), "grey": (107, 115, 133)}
_FONT = None

STR = {
    "tr": {"position": "Konum", "screen": "Ekran", "primary": "ana", "lock": "Konumu kilitle",
           "manual": "Elle (sürükle ve kilitle)", "safe": "Güvenli yer", "follow": "Görev çubuğuyla hareket et","island_show": "Yüzen adayı göster", "island_hide": "Yüzen adayı gizle", "mute": "Bildirimleri sustur",
           "privacy": "Gizlilik modu", "autostart": "Başlangıçta çalıştır", "quit": "Çıkış", "open": "Paneli aç/kapat",
           "calm": "sakin", "work": "çalışıyor", "wait": "seni bekliyor", "err": "hata"},
    "en": {"position": "Position", "screen": "Display", "primary": "primary", "lock": "Lock position",
           "manual": "Manual (drag and lock)", "safe": "Safe position", "follow": "Follow taskbar","island_show": "Show floating island", "island_hide": "Hide floating island", "mute": "Mute notifications",
           "privacy": "Privacy mode", "autostart": "Run at startup", "quit": "Quit", "open": "Toggle panel",
           "calm": "calm", "work": "working", "wait": "waiting for you", "err": "errors"},
}


def _font(size):
    global _FONT
    for name in ("segoeuib.ttf", "arialbd.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def make_icon(status="grey", count=0, size=64):
    """Siyah yuvarlak kare + durum rengi nokta + sag altta sayi rozeti."""
    col = COLORS.get(status, COLORS["grey"])
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((2, 2, size - 3, size - 3), radius=size // 4, fill=(0, 0, 0, 255),
                        outline=(255, 255, 255, 70), width=2)
    r = size * 0.19
    cx, cy = size * 0.36, size * 0.38
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=col + (255,))
    if count > 0:
        txt = str(count) if count < 10 else "9+"
        br = size * 0.30
        bx, by = size * 0.68, size * 0.68
        d.ellipse((bx - br, by - br, bx + br, by + br), fill=col + (255,))
        f = _font(int(size * 0.40))
        d.text((bx, by), txt, font=f, fill=(0, 0, 0, 255), anchor="mm")
    return im