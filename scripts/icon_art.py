"""アプリのアイコンの絵。

牌は 用意した中牌の絵（scripts/icon_tile.png、地を抜いた透過 PNG）をそのまま使い、
麻雀卓のような緑の地に影を付けて置く。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

TILE = Path(__file__).with_name("icon_tile.png")
BG_IN, BG_OUT = (36, 128, 78), (7, 52, 30)   # 卓の緑（中心が明るく、外へ暗く）


def shadow(img: Image.Image, box, r, dx, dy, blur, alpha=150) -> None:
    x0, y0, x1, y1 = box
    sh = Image.new("L", img.size, 0)
    ImageDraw.Draw(sh).rounded_rectangle([x0 + dx, y0 + dy, x1 + dx, y1 + dy], r, fill=alpha)
    sh = sh.filter(ImageFilter.GaussianBlur(blur))
    img.paste(Image.new("RGBA", img.size, (0, 0, 0, 255)), (0, 0), sh)


def felt(size: int, cx=0.5, cy=0.42, spread=0.95, seed=7) -> Image.Image:
    """中心から外へ暗くなる緑に、ラシャのような細かい粒を少し乗せた地。"""
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32) / size
    t = np.clip(np.hypot(xx - cx, yy - cy) / (0.75 * spread), 0, 1) ** 1.4
    inner, outer = np.array(BG_IN, np.float32), np.array(BG_OUT, np.float32)
    rgb = inner * (1 - t[..., None]) + outer * t[..., None]
    grain = np.random.default_rng(seed).normal(0, 3.0, (size, size)).astype(np.float32)
    rgb = np.clip(rgb + grain[..., None], 0, 255).astype(np.uint8)
    return Image.fromarray(rgb, "RGB").convert("RGBA")


def draw(size: int, scale: float = 1.0) -> Image.Image:
    """size 四方の絵（角は丸めない。丸めるのは端末の側）。scale < 1 で、地はそのままに牌を小さく置く
    （Android の型抜き用 maskable）。"""
    S = 1024
    img = felt(S)
    tile = Image.open(TILE).convert("RGBA")
    th = S * 0.84 * scale
    tw = th * tile.width / tile.height
    x0 = (S - tw) / 2
    y0 = (S - th) / 2 - S * 0.012 * scale
    shadow(img, (x0, y0, x0 + tw, y0 + th), tw * 0.10, 0, th * 0.035, tw * 0.05, 165)
    t = tile.resize((round(tw), round(th)), Image.LANCZOS)
    img.alpha_composite(t, (round(x0), round(y0)))
    return img.convert("RGB").resize((size, size), Image.LANCZOS)
