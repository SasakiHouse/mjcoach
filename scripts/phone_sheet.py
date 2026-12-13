"""スマホの横向きの画面の画像を 1 枚にまとめる（利用者に見せる用）。
使い方:  phone_shot.py と phone_play_check.py で撮った後に
        python scripts\\phone_sheet.py   →  _cache\\shots\\phone\\phone_sheet.png（Start-Process でフォトに開いて見せる）
"""
from __future__ import annotations

from pathlib import Path

from playwright.sync_api import sync_playwright

SHOTS = Path(__file__).resolve().parents[1] / "_cache" / "shots" / "phone"
HERE = SHOTS
ITEMS = [
    ("play_selected_1.png", "1. 自分の番。牌を 1 回押すと選ぶ（持ち上がる）、もう 1 回で切る。右上は直前の手の評価"),
    ("play_call_1.png", "2. 鳴きを聞かれた時"),
    ("play_bad_open_1.png", "3. 悪手の時。右からコーチの欄が出る（理由と事実はこの中。OK で閉じる）"),
    ("play_bad_closed_1.png", "4. 欄を閉じて卓を見ている時。右下の OK でも続けられる"),
    ("play_modal_1.png", "5. 局の結果"),
    ("iphone17_3_viewer_nav.png", "6. 牌譜の見直し。右下のボタンで局面を送る"),
    ("iphone17_4_worst_m4_k18.png", "7. いちばん混む形（相手 3 人が副露 4 つ・河 18 枚）。右上のカードは下家の副露に被らない"),
    ("iphone17_4_worst_m1_k18.png", "8. 副露 1 つ・河 18 枚"),
]


def main() -> None:
    cells = "".join(
        f'<figure><img src="{(SHOTS / f).as_uri()}"><figcaption>{cap}</figcaption></figure>' for f, cap in ITEMS if (SHOTS / f).exists()
    )
    html = f"""<!doctype html><meta charset="utf-8"><style>
      body {{ margin: 0; padding: 18px; background: #10151c; color: #e9eef6; font-family: "Yu Gothic UI", Meiryo, sans-serif; }}
      h1 {{ font-size: 22px; margin: 0 0 12px; }}
      .grid {{ display: grid; grid-template-columns: 874px 874px; gap: 18px; }}
      figure {{ margin: 0; }} img {{ width: 874px; height: 402px; display: block; border-radius: 22px; border: 2px solid #3c4a5e; }}
      figcaption {{ font-size: 17px; margin-top: 6px; }}
    </style><h1>スマホの横向きの画面（iPhone 17 の大きさ 874×402。左右はノッチの分を空けてある）</h1><div class="grid">{cells}</div>"""
    page_file = HERE / "phone_sheet.html"
    page_file.write_text(html, encoding="utf-8")
    with sync_playwright() as pw:
        b = pw.chromium.launch(channel="msedge", headless=True)
        p = b.new_page(viewport={"width": 1802, "height": 900}, device_scale_factor=1.5)
        p.goto(page_file.as_uri())
        p.wait_for_timeout(300)
        p.screenshot(path=str(HERE / "phone_sheet.png"), full_page=True)
        b.close()
    print("作った:", HERE / "phone_sheet.png")


if __name__ == "__main__":
    main()
