"""スマホ版のアイコンの絵（案 A: 黒い地に、赤い「中」の牌と、おすすめの印 ▼）。

書体（フォント）は使わない。「中」も図形で描くので、どの PC・クラウドで作っても同じ絵になる
（以前は Windows の書体で字を書いていて、書体の無い所で作ると字が消えた）。
自前で描いた絵（どこかの絵・ロゴは使わない）。scripts\\mobile_pwa.py の make_icons が呼ぶ。
"""
from __future__ import annotations

from PIL import Image, ImageDraw, ImageFilter

BG_IN, BG_OUT = (52, 58, 72), (14, 16, 22)    # 地: 真ん中の少し上が明るい黒
RED = (214, 32, 40)                             # 「中」
GOLD = (255, 196, 60)                           # ▼（アシストの印と同じ形）
FACE, SIDE, BACK = (250, 247, 238), (222, 212, 182), (30, 120, 96)   # 牌の面・厚み・裏


def _background(s: int) -> Image.Image:
    img = Image.new("RGB", (s, s), BG_OUT)
    d = ImageDraw.Draw(img)
    n = 80
    for i in range(n):   # 外から中へ、少しずつ明るい円を重ねる
        t = i / (n - 1)
        r = int(s * 0.95 * (1 - t) + s * 0.02)
        c = tuple(int(a + (b - a) * t) for a, b in zip(BG_OUT, BG_IN))
        cx, cy = s // 2, int(s * 0.35)
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=c)
    return img.filter(ImageFilter.GaussianBlur(s // 60)).convert("RGBA")


def _chun(d: ImageDraw.ImageDraw, cx: float, cy: float, w: float, stroke: float) -> None:
    """「中」を図形で: 横長の枠と、縦の棒"""
    bh = w * 0.56
    d.rounded_rectangle([cx - w / 2, cy - bh / 2 - w * 0.06, cx + w / 2, cy + bh / 2 - w * 0.06],
                        radius=stroke * 0.6, outline=RED, width=int(stroke))
    d.rounded_rectangle([cx - stroke / 2, cy - w * 0.62, cx + stroke / 2, cy + w * 0.62], radius=stroke * 0.45, fill=RED)


def draw(size: int, scale: float = 1.0) -> Image.Image:
    """size 四方の絵（角は丸めない。丸めるのは端末の側）。scale < 1 で、地はそのままに牌と ▼ を小さく置く
    （Android の型抜き用 maskable）。"""
    s = 1024
    img = _background(s)
    k = scale
    # 牌（影・裏・厚み・面）
    tw, th = s * 0.50 * k, s * 0.66 * k
    cx, cy = s / 2, s / 2 + s * 0.085 * k
    x0, y0 = cx - tw / 2, cy - th / 2
    r = tw * 0.14
    shadow = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle([x0 + tw * 0.04, y0 + th * 0.12, x0 + tw * 1.04, y0 + th * 1.12], r,
                                             fill=(0, 0, 0, 120))
    img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(tw * 0.08)))
    d = ImageDraw.Draw(img)
    t = th * 0.10
    d.rounded_rectangle([x0, y0 + t, x0 + tw, y0 + th + t], r, fill=BACK)
    d.rounded_rectangle([x0, y0 + t * 0.45, x0 + tw, y0 + th + t * 0.45], r, fill=SIDE)
    d.rounded_rectangle([x0, y0, x0 + tw, y0 + th], r, fill=FACE)
    _chun(d, cx, y0 + th * 0.54, tw * 0.62, tw * 0.11)
    # ▼
    w = s * 0.22 * k
    top = y0 - w * 0.62 - s * 0.05 * k
    d.polygon([(cx - w / 2, top), (cx + w / 2, top), (cx, top + w * 0.62)], fill=GOLD)
    return img.convert("RGB").resize((size, size), Image.LANCZOS)
