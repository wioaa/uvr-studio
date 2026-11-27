"""生成应用图标 assets/app.ico。

设计：深色圆角底 + 蓝绿双色声波，与界面主题（#12141a / #4d8dff / #31d0a0）一致。
只在打包时用一次，不参与运行时。
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw

BG = (18, 20, 26, 255)          # #12141a
BG_TOP = (35, 40, 51, 255)      # #232833
ACCENT = (77, 141, 255, 255)    # #4d8dff
GREEN = (49, 208, 160, 255)     # #31d0a0

OUT = Path(__file__).resolve().parents[1] / "uvr_gui" / "assets" / "app.ico"


def render(size: int) -> Image.Image:
    scale = 4  # 超采样后缩小，边缘才平滑
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # 圆角底板，竖向渐变
    radius = int(s * 0.22)
    plate = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    grad = Image.new("RGBA", (1, s))
    for y in range(s):
        t = y / max(1, s - 1)
        grad.putpixel(
            (0, y),
            tuple(
                int(BG_TOP[i] + (BG[i] - BG_TOP[i]) * (t ** 0.8)) for i in range(3)
            )
            + (255,),
        )
    grad = grad.resize((s, s))
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, s - 1, s - 1], radius=radius, fill=255)
    plate.paste(grad, (0, 0), mask)
    img.alpha_composite(plate)
    draw = ImageDraw.Draw(img)

    # 中间声波：左蓝右绿，对称竖条，长度按正弦包络
    bars = 7
    usable = s * 0.62
    bar_w = usable / (bars * 2 - 1)
    x0 = (s - usable) / 2
    cx = (bars - 1) / 2
    for i in range(bars):
        # 中间高、两边低
        env = math.cos((i - cx) / (cx + 0.6) * math.pi / 2) ** 1.4
        h = s * (0.14 + 0.42 * env)
        x = x0 + i * bar_w * 2
        y1 = (s - h) / 2
        y2 = (s + h) / 2
        color = ACCENT if i <= cx else GREEN
        if i == int(cx):  # 正中一根用渐变过渡色
            color = (60, 175, 220, 255)
        draw.rounded_rectangle(
            [x, y1, x + bar_w, y2], radius=bar_w / 2, fill=color
        )

    return img.resize((size, size), Image.LANCZOS)


def main() -> int:
    sizes = [16, 24, 32, 48, 64, 128, 256]
    frames = [render(n) for n in sizes]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    frames[-1].save(OUT, format="ICO", sizes=[(n, n) for n in sizes])
    png = OUT.with_suffix(".png")
    frames[-1].save(png)
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes)")
    print(f"wrote {png}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
