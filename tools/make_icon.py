"""NEW-32: build the DFR Manager app icon from the Omega square (assets/source/omega-square.png).

Layout follows the DFR Writer icon (assets/source/dfr-writer-reference.png, 512 x 512): the square art at
x 76..436 / y 20..378 on a navy field, a full-width 6 px divider at y 398, then a darker banner with the name in
bold white all-caps sans-serif. NEW-32 colours: the art's cyan/teal glow is recoloured to Broncos-style orange
(#FB4F14), navy background (#002244), orange divider, white text.

  python3 tools/make_icon.py [path/to/OpenSans-variable-or-bold.ttf]

Writes web/icon-512.png, web/icon-256.png, web/icon-192.png, web/icon-64.png, web/icon-32.png,
web/dfr-manager.ico (16-256 px; 16-48 px use the square art only, where text would be unreadable)
and assets/dfr-manager.ico (the same file, for the exe). Needs Pillow; build-time only.
"""
import colorsys
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

APP = Path(__file__).resolve().parent.parent
SRC = APP / "assets" / "source" / "omega-square.png"
FONT = sys.argv[1] if len(sys.argv) > 1 else "/usr/share/fonts/truetype/sand-box/google/Open Sans/OpenSans-VariableFont_wdth,wght.ttf"
NAVY, BANNER, ORANGE, WHITE = (0, 34, 68), (0, 22, 46), (251, 79, 20), (255, 255, 255)
ORANGE_HUE = 16 / 360


def recolour(img: Image.Image) -> Image.Image:
    """Cyan/teal (hue ~165-200 deg) becomes orange; the blue field is pulled slightly toward navy."""
    out = []
    for r, g, b in img.convert("RGB").get_flattened_data() if hasattr(img, "get_flattened_data") else img.convert("RGB").getdata():
        h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        deg = h * 360
        # weight 1 inside the teal band, fading out toward blue (215 deg) so edges stay smooth
        w = 1.0 if 140 <= deg <= 195 else max(0.0, 1 - (deg - 195) / 20) if 195 < deg < 215 else max(0.0, 1 - (140 - deg) / 20) if 120 < deg < 140 else 0.0
        w *= min(1.0, s * 2)
        if w > 0:
            nr, ng, nb = colorsys.hsv_to_rgb(ORANGE_HUE, min(1.0, s * 0.9 + 0.12), min(1.0, v * 1.12 + 0.03))
            r2, g2, b2 = (nr * 255 * w + r * (1 - w), ng * 255 * w + g * (1 - w), nb * 255 * w + b * (1 - w))
        else:  # blue field: a little deeper, toward Broncos navy
            r2, g2, b2 = r * 0.8, g * 0.82, b * 0.9
        out.append((int(r2), int(g2), int(b2)))
    res = Image.new("RGB", img.size)
    res.putdata(out)
    return res


def bold_font(size):
    font = ImageFont.truetype(FONT, size)
    try:
        font.set_variation_by_axes([760, 100])  # Open Sans variable font: weight 760 (bold, like the Writer banner)
    except Exception:
        pass  # a static bold font file
    return font


def build(square: Image.Image, text="DFR MANAGER") -> Image.Image:
    canvas = Image.new("RGB", (512, 512), NAVY)
    canvas.paste(square.resize((360, 358), Image.LANCZOS), (76, 20))
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((0, 398, 511, 403), fill=ORANGE)
    draw.rectangle((0, 404, 511, 511), fill=BANNER)
    size = 72  # cap height ~52 px like "DFR WRITER"; shrink until it fits the reference's 30..486 text width
    while True:
        font = bold_font(size)
        left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
        if right - left <= 456 or size <= 40:
            break
        size -= 1
    x = (512 - (right - left)) / 2 - left
    y = 429 + (55 - (bottom - top)) / 2 - top
    draw.text((x, y), text, font=font, fill=WHITE)
    return canvas


def main():
    square = recolour(Image.open(SRC))
    full = build(square)
    web = APP / "web"
    for size in (512, 256, 192, 64, 32):
        full.resize((size, size), Image.LANCZOS).save(web / f"icon-{size}.png", optimize=True)
    small = Image.new("RGB", (512, 512), NAVY)
    small.paste(square.resize((480, 480), Image.LANCZOS), (16, 16))
    frames = {s: (small if s <= 48 else full).resize((s, s), Image.LANCZOS) for s in (16, 24, 32, 48, 64, 128, 256)}
    for target in (web / "dfr-manager.ico", APP / "assets" / "dfr-manager.ico"):
        frames[256].save(target, format="ICO", sizes=[(s, s) for s in frames], append_images=[frames[s] for s in frames if s != 256])
    small.resize((64, 64), Image.LANCZOS).save(web / "icon-mark-64.png", optimize=True)
    print("icon written:", ", ".join(sorted(p.name for p in web.glob("icon-*.png"))), "+ dfr-manager.ico")


if __name__ == "__main__":
    main()
