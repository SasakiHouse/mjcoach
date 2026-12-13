"""スマホ単体版を「ホーム画面に置けて、オフラインでも開けるアプリ」の形にする部品（scripts\\build_mobile.py が呼ぶ）。

  make_icons(out)      アイコン: icon-180.png（iPhone のホーム画面）・icon-192.png・icon-512.png（Android）・
                       icon-maskable-512.png（Android の丸や角丸の型抜き用。絵を小さめに置く）
  write_manifest(out)  manifest.webmanifest（名前・横向き・全画面・アイコン）
  HEAD_TAGS            index.html の <head> に足すタグ（マニフェスト・iPhone 用の指定）
  write_sw(out)        sw.js: mobile\\web\\sw.js のひな形に、ファイルの一覧（名前と中身の印）と版を埋める。
                       ほかのファイルを全部置き終わった後、最後に呼ぶ

絵は scripts\\make_icon.py の牌（自前で描いた「中」）を、卓の色の地に置く。
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
import make_icon  # noqa: E402

PROJ = Path(__file__).resolve().parents[1]
SW_TEMPLATE = PROJ / "mobile" / "web" / "sw.js"
APP_NAME = "麻雀コーチ"
BG = "#0a0f16"

HEAD_TAGS = f"""<!-- スマホ単体版（scripts/build_mobile.py が足した）: ホーム画面に置いた時の名前・絵・全画面の指定 -->
<link rel="manifest" href="manifest.webmanifest">
<meta name="theme-color" content="{BG}">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="{APP_NAME}">
<link rel="apple-touch-icon" href="icon-180.png">
"""


def _icon(size: int, tile: float) -> Image.Image:
    """卓の色の地（真ん中が明るい緑）に、牌の絵を幅の tile 倍で置く。角は丸めない（丸めるのは端末の側）。"""
    big = size * 2
    img = Image.new("RGB", (big, big), (21, 83, 63))
    d = ImageDraw.Draw(img)
    steps = 48
    for i in range(steps):   # 外から中へ、少しずつ明るい円を重ねる
        t = i / (steps - 1)
        r = int(big * 0.78 * (1 - t) + big * 0.05)
        c = tuple(int(a + (b - a) * t) for a, b in zip((21, 83, 63), (47, 154, 120)))
        cx, cy = big // 2, int(big * 0.46)
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=c)
    t_img = make_icon.draw(int(big * tile))
    # make_icon の牌は上に寄っている（下に厚みの分の空き）ので、少し下げて真ん中に見せる
    img.paste(t_img, ((big - t_img.width) // 2, (big - t_img.height) // 2 + int(big * tile * 0.03)), t_img)
    return img.resize((size, size), Image.LANCZOS)


def make_icons(out: Path) -> list[str]:
    files = {"icon-180.png": (180, 0.82), "icon-192.png": (192, 0.82), "icon-512.png": (512, 0.82),
             "icon-maskable-512.png": (512, 0.62)}
    for name, (size, tile) in files.items():
        _icon(size, tile).save(out / name, optimize=True)
    return list(files)


def write_manifest(out: Path) -> None:
    manifest = {
        "name": APP_NAME, "short_name": APP_NAME, "lang": "ja",
        "description": "麻雀 AI「Mortal」3 体と打ち、判断がズレたらその場で指摘する練習ツール",
        "start_url": "./", "scope": "./",
        "display": "fullscreen", "display_override": ["fullscreen", "standalone"],
        "orientation": "landscape",
        "background_color": BG, "theme_color": BG,
        "icons": [
            {"src": "icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": "icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    }
    (out / "manifest.webmanifest").write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n",
                                              encoding="utf-8", newline="\n")


def file_marks(out: Path) -> dict[str, str]:
    """dist\\mobile の中の全部のファイル（sw.js 以外）の、名前 → 中身の印（SHA-256 の先頭 16 桁）。"""
    marks: dict[str, str] = {}
    for f in sorted(out.rglob("*")):
        if f.is_file() and f.relative_to(out).as_posix() != "sw.js":
            marks[f.relative_to(out).as_posix()] = hashlib.sha256(f.read_bytes()).hexdigest()[:16]
    return marks


def write_sw(out: Path) -> tuple[str, int]:
    """sw.js を書き出す。返すのは（版、しまうファイルの数）。版 = 全部の印をまとめた印（1 つでも変わると変わる）。"""
    marks = file_marks(out)
    version = hashlib.sha256(json.dumps(marks, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:12]
    text = SW_TEMPLATE.read_text(encoding="utf-8")
    for key in ('"__VERSION__"', "__FILES__"):
        if text.count(f"const {'VERSION' if 'VERSION' in key else 'FILES'} = {key};") != 1:
            sys.exit(f"mobile\\web\\sw.js のひな形に {key} を埋める行が 1 つだけあるはず")
    text = text.replace('const VERSION = "__VERSION__";', f"const VERSION = {json.dumps(version)};")
    text = text.replace("const FILES = __FILES__;",
                        "const FILES = " + json.dumps(marks, ensure_ascii=False, indent=1, sort_keys=True) + ";")
    (out / "sw.js").write_text(text, encoding="utf-8", newline="\n")
    return version, len(marks)
