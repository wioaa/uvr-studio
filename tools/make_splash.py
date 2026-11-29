#!/usr/bin/env python
"""生成启动画面 uvr_gui/assets/splash.png。

PyInstaller 的 splash 只认图片文件，不认代码绘制，所以这里预先生成一张。
改配色或文案后重跑一次即可：

    python tools/make_splash.py
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "uvr_gui" / "assets" / "splash.png"

W, H = 520, 300
BG = (18, 20, 26)
PANEL = (29, 33, 43)
TEXT = (231, 234, 240)
DIM = (139, 148, 167)
ACCENT = (77, 141, 255)
GREEN = (49, 208, 160)
PURPLE = (160, 108, 255)
AMBER = (240, 180, 41)

FONTS = [
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\segoeui.ttf",
]


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    order = FONTS if bold else FONTS[1:] + FONTS[:1]
    for path in order:
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            continue
    return ImageFont.load_default()


def main() -> int:
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)

    # 顶部细渐变条：用三条色带暗示「多音轨」
    bands = [ACCENT, GREEN, PURPLE, AMBER]
    seg = W // len(bands)
    for i, color in enumerate(bands):
        d.rectangle([i * seg, 0, (i + 1) * seg if i < len(bands) - 1 else W, 3], fill=color)

    # 背景网格：很淡，只为让整块纯色不显得空
    for x in range(0, W, 28):
        d.line([(x, 0), (x, H)], fill=(24, 27, 35), width=1)
    for y in range(0, H, 28):
        d.line([(0, y), (W, y)], fill=(24, 27, 35), width=1)

    # 波形图标：一列竖条，中间高两边低
    bars = [7, 14, 24, 37, 52, 64, 52, 37, 61, 46, 28, 17, 10]
    total = len(bars) * 7
    x0 = (W - total) // 2
    base_y = 96
    for i, h in enumerate(bars):
        color = ACCENT if i < len(bars) // 2 else GREEN
        # 越靠边缘越暗，做出一点纵深
        alpha = 0.55 + 0.45 * (1 - abs(i - (len(bars) - 1) / 2) / ((len(bars) - 1) / 2))
        c = tuple(int(v * alpha + BG[j] * (1 - alpha)) for j, v in enumerate(color))
        x = x0 + i * 7
        d.rounded_rectangle([x, base_y - h, x + 4, base_y + h], radius=2, fill=c)

    # 标题
    d.text((W // 2, 200), "UVR Studio", font=_font(30, bold=True), fill=TEXT, anchor="mm")
    d.text(
        (W // 2, 230),
        "人声分离 · Demucs / MDX / Roformer",
        font=_font(13),
        fill=DIM,
        anchor="mm",
    )

    # 左下角版本，右下角留给 PyInstaller 的进度文字（text_pos 在这儿）
    try:
        sys.path.insert(0, str(ROOT))
        from uvr_gui import __version__

        d.text((20, 284), f"v{__version__}", font=_font(11), fill=(93, 101, 119), anchor="lm")
    except Exception:
        pass

    # 底部提示行的底衬，让白色进度文字在网格上也清楚
    d.rectangle([0, H - 34, W, H], fill=(23, 26, 33))
    d.line([(0, H - 34), (W, H - 34)], fill=(43, 49, 64), width=1)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    img.save(OUT, "PNG", optimize=True)
    print(f"已生成 {OUT}  ({W}x{H}, {OUT.stat().st_size / 1024:.1f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
