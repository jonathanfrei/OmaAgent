#!/usr/bin/env python3
"""Generate OmaAgent icons from the widget's robot glyph (md-robot, U+F06A9,
the glyph the agents panel hero/notification uses) in the current Omarchy
theme colors: cream robot on the theme background, full-bleed like the
screenshot's widget icon. Re-run after a theme change to recolor."""
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "static" / "icons"
OUT.mkdir(parents=True, exist_ok=True)
FONT = "/usr/share/fonts/TTF/CaskaydiaMonoNerdFont-Regular.ttf"
GLYPH = "\U000F06A9"  # 󰚩 md-robot

import os
HOME = Path(os.environ["HOME"])
colors_path = HOME / ".local/state/omarchy/current/theme/colors.toml"
text = colors_path.read_text()
def col(key, fallback):
    m = re.search(rf'^{key}\s*=\s*"(#[0-9A-Fa-f]{{6}})"', text, re.M)
    return m.group(1) if m else fallback

BG = col("background", "#0b0401")
FG = col("foreground", "#EDDDC3")
DARK = col("dark_background", "#080301")


def robot(size, fg):
    """Transparent PNG with just the glyph, tightly cropped."""
    font = ImageFont.truetype(FONT, int(size * 0.9))
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    bbox = d.textbbox((0, 0), GLYPH, font=font)
    w, h = bbox[2] - bbox[0], bbox[3] - bbox[1]
    d.text(((size - w) / 2 - bbox[0], (size - h) / 2 - bbox[1]), GLYPH, font=font, fill=fg)
    return img.crop(img.getbbox())


def app_icon(size, maskable=False):
    img = Image.new("RGB", (size, size), BG)
    glyph = robot(size, FG + "FF")
    scale = 0.58 if not maskable else 0.48  # maskable keeps clear of the safe zone
    gw = int(size * scale)
    glyph = glyph.resize((gw, int(gw * glyph.height / glyph.width)), Image.LANCZOS)
    img.paste(glyph, ((size - glyph.width) // 2, (size - glyph.height) // 2), glyph)
    return img


for name, size, maskable in [
    ("icon-180.png", 180, False), ("icon-192.png", 192, False),
    ("icon-512.png", 512, False), ("icon-maskable-512.png", 512, True),
    ("icon-32.png", 32, False),
]:
    app_icon(size, maskable).save(OUT / name)

# In-page hero robot, in both theme modes (picked by the API's theme.mode).
robot(512, FG + "FF").save(OUT / "robot-light.png")
robot(512, "#171008FF").save(OUT / "robot-dark.png")
# Favicon: glyph only on the theme background.
app_icon(64).save(OUT / "favicon-64.png")
print(f"icons written to {OUT} (bg={BG} fg={FG})")
