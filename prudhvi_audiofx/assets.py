from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw
from PySide6.QtGui import QIcon, QPixmap


def assets_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "assets"
    return Path(__file__).resolve().parent.parent / "assets"


def render_app_icon_image(size: int = 256) -> Image.Image:
    """Render the PrudhviAudioFx launcher icon matching Android ic_launcher_foreground.xml."""
    s = size
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded obsidian gradient background
    margin = int(s * 0.04)
    radius = int(s * 0.22)
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [margin, margin, s - margin, s - margin], radius=radius, fill=255
    )

    grad = Image.new("RGBA", (s, s), (11, 13, 24, 255))
    gdraw = ImageDraw.Draw(grad)
    for y in range(s):
        t = y / max(1, s - 1)
        r = int(20 * (1 - t) + 8 * t)
        g = int(14 * (1 - t) + 10 * t)
        b = int(46 * (1 - t) + 22 * t)
        gdraw.line([(0, y), (s, y)], fill=(r, g, b, 255))

    # Subtle top violet glow
    glow = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    gl = ImageDraw.Draw(glow)
    cx, cy = s // 2, int(s * 0.28)
    for rad in range(int(s * 0.45), 0, -4):
        alpha = int(38 * (1 - rad / (s * 0.45)) ** 2)
        gl.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=(124, 58, 237, alpha))
    grad = Image.alpha_composite(grad, glow)

    img.paste(grad, (0, 0), mask)
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle(
        [margin, margin, s - margin, s - margin],
        radius=radius,
        outline=(255, 255, 255, 36),
        width=max(2, s // 96),
    )

    # 5 Equalizer bars (Bass / Mid / Treble / Spatial)
    def sc(v: float) -> int:
        return int(round(v / 108.0 * s))

    bars = [
        (26, 44, 7, 20, (167, 139, 250, 255)),  # Violet
        (38, 32, 7, 44, (196, 181, 253, 255)),  # Soft Violet
        (50.5, 24, 7, 60, (255, 255, 255, 255)),  # White center
        (63, 35, 7, 38, (56, 189, 248, 255)),   # Cyan
        (75, 46, 7, 16, (34, 197, 94, 255)),    # Emerald
    ]
    for x, y, w, h, color in bars:
        draw.rounded_rectangle(
            [sc(x), sc(y), sc(x + w), sc(y + h)],
            radius=max(2, sc(w * 0.45)),
            fill=color,
        )

    # Subtle spatial orbit arc below bars
    arc_box = [sc(20), sc(56), sc(88), sc(84)]
    draw.arc(arc_box, start=10, end=170, fill=(139, 92, 246, 255), width=max(2, sc(2.6)))

    return img


def ensure_icon_files(target_dir: Path | None = None) -> tuple[Path, Path]:
    out = target_dir or assets_dir()
    out.mkdir(parents=True, exist_ok=True)
    png_path = out / "prudhviaudiofx.png"
    ico_path = out / "prudhviaudiofx.ico"
    img = render_app_icon_image(256)
    img.save(png_path, "PNG")
    img.save(ico_path, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
    return png_path, ico_path


def load_qt_icon() -> QIcon:
    d = assets_dir()
    ico = d / "prudhviaudiofx.ico"
    png = d / "prudhviaudiofx.png"
    if ico.is_file():
        return QIcon(str(ico))
    if png.is_file():
        return QIcon(QPixmap(str(png)))
    # Render in memory if assets aren't present
    img = render_app_icon_image(128)
    from PySide6.QtGui import QImage
    data = img.tobytes("raw", "RGBA")
    qimg = QImage(data, img.width, img.height, QImage.Format.Format_RGBA8888)
    return QIcon(QPixmap.fromImage(qimg.copy()))
