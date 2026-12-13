"""スマホの横向きの大きさで画面を撮る（見た目を直す時に使う）。

使い方:  確認用のサーバー（scripts\\test_server.ps1）を動かし、同じ窓で $env:MJCOACH_PORT = '8771' を入れてから
        python scripts\\phone_shot.py [名前=iphone17] [局=1] [何手目=95]
画像は _cache\\shots\\phone\\<名前>_*.png。見直しのボタン（右下）と右上の小さいカードが動くかも確かめる。
試しの値を入れて撮る時: $env:PHONE_CSS = "--zoom: 1.2; --tilt: 45deg; --ptop: -0.107;"  $env:PHONE_TAG = "_z120"
大きさ（CSS の px）: iphone17 = 874x402（ホーム画面から開いた時）、safari = 874x340（Safari の中で開いた時の目安）、
                   se = 667x375、android = 915x412
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _guard import require_test_server  # noqa: E402

PROJ = Path(__file__).resolve().parents[1]
SHOTS = PROJ / "_cache" / "shots" / "phone"
URL = f"http://127.0.0.1:{os.environ.get('MJCOACH_PORT') or 8765}/"
# 名前の終わりが p の物は縦に持った時（画面ごと 90 度回して出す。phone.css の html.phone-portrait）
SIZES = {"iphone17": (874, 402), "safari": (874, 340), "se": (667, 375), "android": (915, 412),
         "iphone17p": (402, 874), "sep": (375, 667), "androidp": (412, 915)}
# 並びの左・右・下の余白（iPhone 17 の目安）。縦に持った時は 左 = スマホの上の時計と電池の帯（59。画面の全体を
# その分だけ下げる = phone.css の --pst）、右 = スマホの下（34）、下 = スマホの左（0）
SAFE = {"iphone17": (59, 59, 21), "safari": (59, 59, 21), "iphone17p": (59, 34, 0), "sep": (20, 0, 0)}

# いちばん混む形をまねる: 相手 3 人に副露 n 個、全員の河に k 枚（見直し中の局面を書き換えて描き直す）
WORST_JS = """([nMeld, nKawa, nWaits]) => {
  const s = JSON.parse(JSON.stringify(viewing.s));
  const me = s.human === null || s.human === undefined ? 0 : s.human;
  const M = [
    { type: "pon", tiles: ["E", "E", "E"], pai: "E" },
    { type: "chi", tiles: ["3m", "4m", "5mr"], pai: "3m" },
    { type: "daiminkan", tiles: ["9p", "9p", "9p", "9p"], pai: "9p" },
    { type: "kakan", tiles: ["C", "C", "C", "C"], pai: "C" },
  ];
  const K = ["1m","9m","1p","9p","1s","9s","E","S","W","N","P","F","C","2m","8m","2p","8p","2s","8s","3m","7m","3p","7p","3s"];
  for (const p of s.players) {
    p.kawa = K.slice(0, nKawa).map((pai, i) => ({ pai, riichi: i === 7, called: false, tsumogiri: i % 3 === 0 }));
    if (p.seat === me) continue;
    p.tiles = null; p.tsumo = null; p.has_tsumo = false;
    p.melds = M.slice(0, nMeld).map((m, i) => ({ ...m, target: (p.seat + 1 + (i % 3)) % 4 }));
    p.count = 13 - 3 * nMeld;
  }
  // 待ちの表示（テンパイの時に出る）も出す。nWaits 種（多い形 = 8 種まで）
  const W = [["1m", 3], ["4m", 2], ["7m", 4], ["2p", 1], ["5p", 2], ["8p", 3], ["3s", 2], ["6s", 1]].slice(0, nWaits || 0);
  s.waits = W.length ? { tiles: W, total: W.reduce((a, w) => a + w[1], 0), furiten: false } : null;
  viewing.s = s; render();
}"""

# 卓の上の牌（副露・河）が、角の表示・自分の手に被っていないか、画面の外に出ていないか
OVERLAP_JS = """() => {
  const R = e => { const b = e.getBoundingClientRect(); return { l: b.left, t: b.top, r: b.right, b: b.bottom }; };
  const hudSel = ['#mini-coach', '#info-box', '#toggles', '#waits-box:not([hidden])', '#mini-nav.on', '#mini-ok.on',
                  '#myseat .hand', '#myseat .melds', '#actions button',
                  '.nameplate[data-pos="1"]', '.nameplate[data-pos="2"]', '.nameplate[data-pos="3"]'];
  const hud = hudSel.flatMap(q => [...document.querySelectorAll(q)].map(e => [q, R(e)]));
  // 卓の上の牌の厚み（側面は ::after で、牌の四角に入らない）
  const css = getComputedStyle(document.documentElement);
  const tk2 = parseFloat(css.getPropertyValue('--tk2')) || 0;
  const worst = {};
  const NAME = { melds: '副露', river: '河', standing: '手' };
  const soft = {};
  const note = (key, v, isSoft) => { const w = isSoft ? soft : worst; if (!(key in w) || v > w[key]) w[key] = v; };
  for (const pos of [0, 1, 2, 3]) {
    for (const kind of ['melds', 'river', 'standing']) {
      // 相手の立っている手は、描いた絵（svg の箱 1 つずつ）を測る
      const sel = kind === 'standing' ? '.standing g.hb' : `.${kind} .tile:not(.slot)`;
      for (const t of document.querySelectorAll(`.pseat[data-pos="${pos}"] ${sel}`)) {
        const a = R(t);
        // 手前の厚み（box-shadow）の分。縦長に見える牌は高さが幅の 4/3 なので 0.75 倍
        if (kind !== 'standing') a.b += (a.b - a.t) * tk2 * ((a.b - a.t) > (a.r - a.l) ? 0.75 : 1);
        for (const [q, b] of hud) {
          const ox = Math.min(a.r, b.r) - Math.max(a.l, b.l), oy = Math.min(a.b, b.b) - Math.max(a.t, b.t);
          // 立っている手（裏しか見えない）が名札やボタンの後ろに少し入るのは、数字だけ出す（soft）
          if (ox > 1.5 && oy > 1.5) note(`席${pos} の${NAME[kind]} × ${q}`, Math.round(Math.min(ox, oy)), kind === 'standing');
        }
        if (kind === 'river') for (const q of [0, 1, 2, 3]) {
          if (q === pos) continue;
          for (const o of document.querySelectorAll(`.pseat[data-pos="${q}"] .river .tile, .pseat[data-pos="${q}"] .melds .tile, .pseat[data-pos="${q}"] .standing g.hb`)) {
            const b = R(o);
            const ox = Math.min(a.r, b.r) - Math.max(a.l, b.l), oy = Math.min(a.b, b.b) - Math.max(a.t, b.t);
            if (ox > 4 && oy > 4) note(`席${pos} の河 × 席${q} の牌`, Math.round(Math.min(ox, oy)));
          }
        }
        const out = Math.max(-a.l, -a.t, a.r - innerWidth, a.b - innerHeight);
        if (out > 1.5 && kind !== 'standing') note(`席${pos} の${NAME[kind]} が画面の外`, Math.round(out));
      }
    }
  }
  // 待ちの表示が、ほかの平らな表示（局の表示・便利ボタン・名札・右上のカード・自分の手）に被っていないか
  const wb = document.querySelector('#waits-box:not([hidden])');
  if (wb) {
    const a = R(wb);
    for (const [q, b] of hud) {
      if (q.startsWith('#waits-box')) continue;
      const ox = Math.min(a.r, b.r) - Math.max(a.l, b.l), oy = Math.min(a.b, b.b) - Math.max(a.t, b.t);
      if (ox > 1.5 && oy > 1.5) note(`待ちの表示 × ${q}`, Math.round(Math.min(ox, oy)));
    }
    const out = Math.max(-a.l, -a.t, a.r - innerWidth, a.b - innerHeight);
    if (out > 1.5) note('待ちの表示が画面の外', Math.round(out));
  }
  const tw = e => { const x = document.querySelector(e); return x ? Math.round(x.getBoundingClientRect().width * 10) / 10 : null; };
  return { hits: worst, soft, river_tile_w: [0, 1, 2, 3].map(p => tw(`.pseat[data-pos="${p}"] .river .tile:not(.side)`)) };
}"""


def main() -> None:
    require_test_server()
    name = sys.argv[1] if len(sys.argv) > 1 else "iphone17"
    kyoku = int(sys.argv[2]) if len(sys.argv) > 2 else 1
    step = int(sys.argv[3]) if len(sys.argv) > 3 else 95
    w, h = SIZES[name]
    SHOTS.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=3,
                                  is_mobile=True, has_touch=True)
        page = ctx.new_page()
        page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        page.goto(URL)
        page.wait_for_function("document.querySelector('#conn').textContent === '接続済み'")
        page.wait_for_timeout(300)
        page.screenshot(path=str(SHOTS / f"{name}_0_start.png"))
        page.evaluate("document.querySelector('#tabs button[data-tab=\"games\"]').click()")
        page.wait_for_selector(".game-item", state="attached")
        page.evaluate("document.querySelector('.game-item').click()")
        page.wait_for_selector("#v-kyoku option", state="attached")
        page.wait_for_timeout(300)
        if kyoku:
            page.select_option("#v-kyoku", str(kyoku))
            page.wait_for_timeout(500)
        page.evaluate(f"viewerGoto({step})")
        page.wait_for_timeout(400)
        if name in SAFE:   # 窓なしのブラウザにはノッチの余白が無いので、iPhone の値を入れてまねる
            l, r, b = SAFE[name]
            first = "--pst" if name.endswith("p") else "--sal"
            page.add_style_tag(content=f"html.phone {{ {first}: {l}px !important; --sar: {r}px !important; --sab: {b}px !important; }}")
        if name.endswith("p") and not page.evaluate("document.documentElement.classList.contains('phone-portrait')"):
            errors.append("縦に持った時の印（phone-portrait）が付いていない")
        hb = page.evaluate("document.querySelectorAll('.standing g.hb').length")
        if not hb:
            errors.append("相手の手の絵（.standing g.hb）が 1 つも描かれていない")
        extra = os.environ.get("PHONE_CSS")   # 試しの値。例: "--zoom: 1.2; --tilt: 45deg; --ptop: -0.107"
        tag = os.environ.get("PHONE_TAG") or ""
        if extra:
            page.add_style_tag(content=f"html.phone {{ {extra} }}")
        page.screenshot(path=str(SHOTS / f"{name}{tag}_2_side_open.png"))
        page.evaluate("document.documentElement.classList.remove('side-open')")
        page.wait_for_timeout(400)
        page.screenshot(path=str(SHOTS / f"{name}{tag}_1_board.png"))
        # 見直し中: 引き出しを閉じたまま、右下のボタンで局面を送れるか。右上のカードにその局面の評価が出るか
        if page.evaluate("document.documentElement.classList.contains('phone')"):
            before = page.inner_text("#v-pos")
            page.tap("#mini-nav button:nth-child(3)")
            page.wait_for_timeout(300)
            after = page.inner_text("#v-pos")
            page.tap("#mini-nav button:nth-child(4)")
            page.wait_for_timeout(400)
            mine = page.inner_text("#v-pos")
            mini = page.inner_text("#mini-coach .body").replace("\n", " / ")
            print(f"見直しのボタン: {before} → ▶ {after} → 自分の判断 ▶ {mine} ／ 右上のカード: {mini}")
            page.screenshot(path=str(SHOTS / f"{name}{tag}_3_viewer_nav.png"))
            if before == after or after == mine or "打つと評価" in mini:
                errors.append("見直しのボタンか右上のカードが動いていない")
            # いちばん混む形: 河 18 枚までで被りがあれば失敗。19 枚目からは 3 段目の右へ続くので、長い河（めったに無い）は
            # 自分の河が右下のボタンに、上家の河が自分の手にかかる。これは数字だけ出す
            # 待ちの表示（左上の局の表示の下）も一緒に出す。5 種まで（1 段）は被りがあれば失敗。6 種以上（2 段。めったに無い）は
            # 幅の狭い機種で上家の名札に少しかかるので、数字だけ出す
            for n_meld, n_kawa, n_waits in ((4, 18, 5), (3, 18, 3), (1, 18, 1), (2, 18, 0), (4, 18, 8), (0, 24, 5), (2, 22, 8)):
                page.evaluate(WORST_JS, [n_meld, n_kawa, n_waits])
                page.wait_for_timeout(350)
                res = page.evaluate(OVERLAP_JS)
                page.screenshot(path=str(SHOTS / f"{name}{tag}_4_worst_m{n_meld}_k{n_kawa}_w{n_waits}.png"))
                print(f"副露 {n_meld} つ・河 {n_kawa} 枚・待ち {n_waits} 種: 河の牌の幅 {res['river_tile_w']} px、被り {res['hits'] or 'なし'}"
                      + (f"（相手の立っている手だけ: {res['soft']}）" if res["soft"] else ""))
                if res["hits"] and n_kawa <= 18 and n_waits <= 5:
                    errors.append(f"卓の牌か待ちの表示が被っている（副露 {n_meld}・河 {n_kawa}・待ち {n_waits}）: {res['hits']}")
        # 大きさの数字（牌の幅・手牌の幅・卓の基準）
        info = page.evaluate("""() => {
          const q = s => document.querySelector(s);
          const r = e => { if (!e) return null; const b = e.getBoundingClientRect(); return [Math.round(b.left), Math.round(b.top), Math.round(b.width), Math.round(b.height)]; };
          const myTile = q('#myhand .tile') || q('.myhand .tile');
          return { inner: [innerWidth, innerHeight], stage: r(q('#stage')), side: r(q('#side')), tile: r(myTile),
                   S: getComputedStyle(document.documentElement).getPropertyValue('--S') };
        }""")
        print(name, info)
        browser.close()
    if errors:
        print("ブラウザのエラー:")
        for e in errors[:20]:
            print("  ", e)
        sys.exit(1)
    print("ブラウザのエラーなし")


if __name__ == "__main__":
    main()
