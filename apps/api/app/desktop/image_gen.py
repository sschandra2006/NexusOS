from __future__ import annotations

"""
NEXUS Parametric Drawing / Image Generator using already-installed Pillow.

Creates crisp PNG drawings (house, smiley face, circle, square, rectangle,
triangle, star, heart, line, tree, flower, stick figure, car) strictly inside
`personal/documents/generated/` with optional color extraction and auto-open.
"""

import math
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from app.desktop.doc_gen import DEFAULT_GENERATED_DIR, _resolve_inside_dir, _safe_filename

_COLOR_MAP: Dict[str, Tuple[int, int, int]] = {
    "red": (220, 53, 69),
    "blue": (37, 99, 235),
    "green": (22, 163, 74),
    "yellow": (250, 204, 21),
    "orange": (249, 115, 22),
    "purple": (147, 51, 234),
    "pink": (236, 72, 153),
    "black": (24, 24, 27),
    "brown": (120, 53, 15),
    "cyan": (6, 182, 212),
    "white": (250, 250, 250),
}


def _extract_color(text: str, default: Tuple[int, int, int] = (37, 99, 235)) -> Tuple[str, Tuple[int, int, int]]:
    low = (text or "").lower()
    for name, rgb in _COLOR_MAP.items():
        if re.search(rf"\b{name}\b", low):
            return name, rgb
    return "blue", default


def _star_points(cx: float, cy: float, r_outer: float, r_inner: float, n: int = 5):
    pts = []
    for i in range(n * 2):
        angle = -math.pi / 2 + i * math.pi / n
        r = r_outer if i % 2 == 0 else r_inner
        pts.append((cx + r * math.cos(angle), cy + r * math.sin(angle)))
    return pts


def _heart_points(cx: float, cy: float, scale: float = 11.0):
    pts = []
    for deg in range(0, 360, 4):
        t = math.radians(deg)
        x = 16 * (math.sin(t) ** 3)
        y = -(13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t))
        pts.append((cx + x * scale, cy + y * scale))
    return pts


def generate_drawing(
    subject: str,
    *,
    color: str = "",
    filename: str = "",
    output_dir: Optional[Path] = None,
    open_after: bool = True,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Generate a clean PNG drawing using Pillow and optionally open it."""
    from PIL import Image, ImageDraw  # type: ignore

    low = (subject or "circle").lower().strip()
    color_name, rgb = _extract_color(f"{color} {low}")
    stem_raw = re.sub(r"[^a-zA-Z0-9 _-]+", "", low).strip()[:40] or f"drawing_{int(time.time())}"
    safe_name = _safe_filename(filename or stem_raw, f"drawing_{int(time.time())}", ".png")
    target_dir = Path(output_dir) if output_dir else DEFAULT_GENERATED_DIR
    out_path = _resolve_inside_dir(target_dir, safe_name)

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "provider": "image_gen",
            "path": str(out_path),
            "filename": safe_name,
            "message": f"Would draw '{subject}' ({color_name}) as '{safe_name}'.",
        }

    w, h = 800, 600
    img = Image.new("RGB", (w, h), (248, 250, 252))
    draw = ImageDraw.Draw(img)
    outline = (24, 24, 27)

    if "house" in low or "home" in low:
        draw.rectangle([0, 420, w, h], fill=(134, 239, 172))  # grass
        draw.ellipse([620, 60, 720, 160], fill=(250, 204, 21), outline=(234, 179, 8), width=4)  # sun
        draw.rectangle([500, 160, 545, 250], fill=(120, 53, 15), outline=outline, width=4)  # chimney
        draw.rectangle([240, 270, 560, 460], fill=(254, 243, 199), outline=outline, width=5)  # walls
        draw.polygon([(210, 270), (400, 130), (590, 270)], fill=rgb if color else (220, 53, 69), outline=outline, width=5)  # roof
        draw.rectangle([365, 360, 435, 460], fill=(146, 64, 14), outline=outline, width=4)  # door
        draw.ellipse([420, 405, 430, 415], fill=(250, 204, 21))
        for wx in (275, 465):
            draw.rectangle([wx, 315, wx + 60, 375], fill=(186, 230, 253), outline=outline, width=4)
            draw.line([(wx + 30, 315), (wx + 30, 375)], fill=outline, width=3)
            draw.line([(wx, 345), (wx + 60, 345)], fill=outline, width=3)
    elif "smiley" in low or "smile" in low or "happy face" in low:
        draw.ellipse([200, 100, 600, 500], fill=(250, 204, 21), outline=outline, width=8)
        draw.ellipse([300, 220, 345, 265], fill=outline)
        draw.ellipse([455, 220, 500, 265], fill=outline)
        draw.arc([285, 260, 515, 430], start=15, end=165, fill=outline, width=10)
    elif "star" in low:
        draw.polygon(_star_points(w / 2, h / 2, 200, 82), fill=rgb if color else (250, 204, 21), outline=outline, width=6)
    elif "heart" in low:
        draw.polygon(_heart_points(w / 2, h / 2 - 10, scale=11.0), fill=rgb if color else (220, 53, 69), outline=outline, width=5)
    elif "circle" in low:
        draw.ellipse([220, 120, 580, 480], fill=rgb, outline=outline, width=6)
    elif "square" in low:
        draw.rectangle([240, 140, 560, 460], fill=rgb, outline=outline, width=6)
    elif "rectangle" in low or "box" in low:
        draw.rectangle([160, 180, 640, 420], fill=rgb, outline=outline, width=6)
    elif "triangle" in low:
        draw.polygon([(400, 110), (190, 470), (610, 470)], fill=rgb, outline=outline, width=6)
    elif "line" in low:
        draw.line([(120, 420), (680, 180)], fill=rgb, width=12)
    elif "tree" in low:
        draw.rectangle([0, 470, w, h], fill=(134, 239, 172))
        draw.rectangle([365, 290, 435, 490], fill=(120, 53, 15), outline=outline, width=5)
        draw.ellipse([250, 110, 550, 340], fill=(22, 163, 74), outline=outline, width=5)
    elif "flower" in low:
        draw.rectangle([392, 310, 408, 520], fill=(22, 163, 74))
        for deg in range(0, 360, 60):
            rad = math.radians(deg)
            px, py = 400 + 85 * math.cos(rad), 240 + 85 * math.sin(rad)
            draw.ellipse([px - 52, py - 52, px + 52, py + 52], fill=rgb if color else (236, 72, 153), outline=outline, width=4)
        draw.ellipse([348, 188, 452, 292], fill=(250, 204, 21), outline=outline, width=4)
    elif "stick" in low or "person" in low:
        draw.ellipse([350, 100, 450, 200], fill=(254, 243, 199), outline=outline, width=6)
        draw.line([(400, 200), (400, 370)], fill=outline, width=7)
        draw.line([(310, 260), (490, 260)], fill=outline, width=7)
        draw.line([(400, 370), (330, 490)], fill=outline, width=7)
        draw.line([(400, 370), (470, 490)], fill=outline, width=7)
    elif "car" in low:
        draw.rectangle([0, 430, w, h], fill=(148, 163, 184))
        draw.rectangle([160, 290, 640, 400], fill=rgb, outline=outline, width=6)
        draw.polygon([(250, 290), (310, 205), (500, 205), (560, 290)], fill=(186, 230, 253), outline=outline, width=5)
        draw.ellipse([220, 360, 320, 460], fill=outline)
        draw.ellipse([480, 360, 580, 460], fill=outline)
    else:
        draw.rounded_rectangle([140, 140, 660, 460], radius=32, fill=rgb, outline=outline, width=6)
        draw.text((220, 285), f"Drawing: {subject[:36]}", fill=(255, 255, 255))

    img.save(str(out_path), format="PNG")
    opened = False
    if open_after and sys.platform == "win32":
        try:
            os.startfile(str(out_path))  # type: ignore[attr-defined]
            opened = True
        except Exception:
            pass
    return {
        "ok": True,
        "provider": "image_gen",
        "path": str(out_path),
        "filename": safe_name,
        "opened": opened,
        "message": f"Drew '{subject}' ({color_name}) as '{safe_name}'{' and opened it' if opened else ''}.",
    }
