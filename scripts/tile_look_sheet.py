"""牌の見た目を 1 枚に並べる（参考の画面写真との接写の比較と、直す前・後）。

使い方:  python scripts\\tile_look_sheet.py   →  _cache\\shots\\tile-look\\tile_look_sheet.png（Start-Process でフォトに開いて見せる）
使う画像:
  直す前（now_*.png）   古い CSS（_cache\\tile-look\\style.before.css）の時に tile_look_shot.py now で撮った物
  直した後（real_*.png） tile_look_shot.py real、スマホは phone_shot.py と phone_play_check.py で撮った物
  参考と接写（_cache\\ref-crops\\*.png）  参考にした画面写真（_cache\\ref-jantama。git には入れない）と自分の画面の切り出し。
                                          切り出しは _cache\\ref-tools\\crop.py・crop2.py。無ければその段は空になる
"""
from __future__ import annotations

from pathlib import Path

from playwright.sync_api import sync_playwright

CACHE = Path(__file__).resolve().parents[1] / "_cache"
HERE = CACHE / "shots" / "tile-look"
PHONE = CACHE / "shots" / "phone"
CROPS = CACHE / "ref-crops"
SECTIONS = [
    ("接写の比較（左: 参考にした画面写真の一部／右: 今の麻雀コーチ・スマホの大きさ）", ["参考", "今"], [
        ("河", CROPS / "myriver.png", CROPS / "mine_river.png"),
        ("手牌", CROPS / "hand.png", CROPS / "mine_hand.png"),
        ("自分の副露", CROPS / "mymelds.png", CROPS / "mine_melds.png"),
    ]),
    ("直す前と後", ["直す前（今日の最初）", "今"], [
        ("スマホ（横向き）の全体", HERE / "now_phone.png", HERE / "real_phone.png"),
        ("スマホ: 対局中／いちばん混む形", PHONE / "play_call_1.png", PHONE / "iphone17_4_worst_m4_k18.png"),
        ("卓と捨て牌の接写（PC）", HERE / "now_pc_table.png", HERE / "real_pc_table.png"),
        ("手牌の接写（PC）", HERE / "now_pc_hand.png", HERE / "real_pc_hand.png"),
    ]),
]


def main() -> None:
    body = []
    for title, cols, rows in SECTIONS:
        cells = ['<div class="h"></div>'] + [f'<div class="h">{c}</div>' for c in cols]
        for cap, *files in rows:
            cells.append(f'<div class="r">{cap}</div>')
            for f in files:
                cells.append(f'<div class="c"><img src="{f.as_uri()}"></div>' if f.exists() else '<div class="c"></div>')
        body.append(f'<h2>{title}</h2><div class="g">{"".join(cells)}</div>')
    html = f"""<!doctype html><meta charset="utf-8"><style>
      body {{ margin: 0; padding: 22px; background: #10161f; color: #eef3fa; font-family: "Yu Gothic UI", "Meiryo", sans-serif; }}
      h1 {{ font-size: 26px; margin: 0 0 6px; }} h2 {{ font-size: 21px; margin: 22px 0 10px; color: #ffd25a; }}
      p {{ margin: 0 0 6px; color: #aab7c9; font-size: 17px; }}
      .g {{ display: grid; grid-template-columns: 70px repeat(2, 1300px); gap: 12px; align-items: center; }}
      .h {{ font-size: 20px; font-weight: 800; text-align: center; color: #cfdcf0; }}
      .r {{ font-size: 17px; writing-mode: vertical-rl; text-align: center; color: #aab7c9; }}
      .c img {{ max-width: 100%; max-height: 640px; display: block; margin: 0 auto; border-radius: 10px; border: 1px solid #334155; }}
    </style>
    <h1>牌の見た目（参考の画面写真に合わせて直した）</h1>
    <p>合わせたのは形と比率（絵柄と色は自前のまま）: 河の段をくっつけ、側面は手前の段にだけ見える／側面は「暗い象牙の層＋裏の色の層」が半分ずつ／
       手牌と自分の副露も、表の面の下に手前の側面が見える形／リーチの横向きの牌があっても、ほかの段にすき間を作らない。</p>
    <p>スマホは、段を詰めた分だけ卓を大きくした（iPhone 17 で河の牌の幅 26.9 → 29.5px）。</p>
    {''.join(body)}"""
    out = HERE / "tile_look_sheet.html"
    out.write_text(html, encoding="utf-8")
    with sync_playwright() as pw:
        b = pw.chromium.launch(channel="msedge", headless=True)
        page = b.new_page(viewport={"width": 2760, "height": 1200})
        page.goto(out.as_uri())
        page.wait_for_timeout(500)
        page.screenshot(path=str(HERE / "tile_look_sheet.png"), full_page=True)
        b.close()
    print("作った:", HERE / "tile_look_sheet.png")


if __name__ == "__main__":
    main()
