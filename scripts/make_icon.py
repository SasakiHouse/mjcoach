"""アプリの絵（牌 1 枚に「中」）を作る。launcher\\app.ico（exe 用）と web\\icon.png（ウィンドウ用）。

使い方:  python scripts\\make_icon.py
自前で描く（どこかの絵は使わない）。
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

PROJ = Path(__file__).resolve().parents[1]
FONTS = [r"C:\Windows\Fonts\yumindb.ttf", r"C:\Windows\Fonts\YuGothB.ttc", r"C:\Windows\Fonts\meiryob.ttc",
         r"C:\Windows\Fonts\msgothic.ttc"]


def draw(size: int = 512) -> Image.Image:
    s = size
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # 牌は縦長。厚みは下に 2 層（象牙色と、裏の色）
    w, h = int(s * 0.62), int(s * 0.80)
    x0, y0 = (s - w) // 2, int(s * 0.05)
    r = int(s * 0.07)
    d.rounded_rectangle([x0, y0 + int(s * 0.11), x0 + w, y0 + h + int(s * 0.11)], r, fill=(196, 122, 24, 255))
    d.rounded_rectangle([x0, y0 + int(s * 0.055), x0 + w, y0 + h + int(s * 0.055)], r, fill=(222, 208, 170, 255))
    d.rounded_rectangle([x0, y0, x0 + w, y0 + h], r, fill=(250, 247, 236, 255), outline=(110, 92, 60, 255),
                        width=max(1, s // 96))
    font = None
    for f in FONTS:
        try:
            font = ImageFont.truetype(f, int(s * 0.56))
            break
        except OSError:
            continue
    text = "中"
    box = d.textbbox((0, 0), text, font=font)
    tx = x0 + (w - (box[2] - box[0])) / 2 - box[0]
    ty = y0 + (h - (box[3] - box[1])) / 2 - box[1]
    d.text((tx, ty), text, font=font, fill=(200, 30, 36, 255))
    return img


def main() -> None:
    img = draw(512)
    out_ico = PROJ / "launcher" / "app.ico"
    out_ico.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_ico, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    img.resize((192, 192), Image.LANCZOS).save(PROJ / "web" / "icon.png")
    print("作成:", out_ico, "/", PROJ / "web" / "icon.png")


if __name__ == "__main__":
    main()
