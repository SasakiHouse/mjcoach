"""スマホ単体版（サーバーなし・ブラウザの中だけで動く版）を、配る形（静的なファイルだけ）にまとめる。

使い方（プロジェクトのフォルダで。PowerShell なら先に . .\\scripts\\env.ps1）:
  python scripts\\build_mobile.py          → dist\\mobile\\（前の中身は消して作り直す。約 10 秒）
確かめる: python scripts\\mobile_check.py   （127.0.0.1 で配って、窓なしの Edge で半荘を打つ）

dist\\mobile\\ はふつうの静的なファイルだけ。HTTPS の置き場所にそのまま置けば動く（COOP/COEP などの特別な
ヘッダーは要らない。onnxruntime-web は 1 スレッドで動かす）。中身:
  index.html          web\\index.html に <script>window.MJ_LOCAL = true</script> を足した物（web\\index.html は変えない）
  app.js style.css phone.css phone.js icon.png tiles\\   画面（web\\ のまま。牌の絵は使う 37 枚だけ）
  mjworker.js mjcore.js mjcore.wasm mjinfer.js           ワーカー・Mortal のルールと打ち手・推論（mobile\\web\\）
  mortal.onnx         Mortal のモデル（ONNX）
  mjapp.zip           Python の中身: mjcoach のうち要る物・mahjong（PyPI）・libriichi の代わり・mjglue.py
  pyodide\\            Pyodide 314.0.8 の要る物だけ（.mjs は .js に名前を変える）
  ort\\                onnxruntime-web 1.31.1 の要る物だけ（同じく .mjs は .js に）
  licenses\\           ライセンスの全文と、入れた物の出どころ（お知らせ.txt）
  mjoffline.js sw.js manifest.webmanifest icon-*.png    ホーム画面に置けて、オフラインでも開けるようにする物
                      （部品は scripts\\mobile_pwa.py。sw.js はファイルの一覧と版を埋めて、いちばん最後に書き出す）
オフラインの確認: python scripts\\mobile_offline_check.py（サーバーを止めても半荘が打てる・版が変わった時の入れ替え）

.mjs を .js に変える理由: .mjs を text/plain で返すサーバーがある（この PC の python -m http.server も。Windows の
登録が .mjs = text/plain のため）。ブラウザは text/plain の ES モジュールを読まない。.js ならどこでも JavaScript。
中身は 1 バイトも変えない（読み込む側 = mjworker.js が新しい名前を指定する）。

元のファイル（_cache は git に入っていない）が無ければ、何が無いかと取り方を出して止まる。
"""
from __future__ import annotations

import gzip
import json
import shutil
import sys
import time
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mobile_pwa  # noqa: E402

PROJ = Path(__file__).resolve().parents[1]
OUT = PROJ / "dist" / "mobile"
SPIKE = PROJ / "_cache" / "mobile-spike" / "web"
ORT_DIST = SPIKE / "package" / "dist"
PYODIDE = SPIKE / "pyodide"
MODEL = SPIKE / "mortal.onnx"
SITE = PROJ / ".venv" / "Lib" / "site-packages"

PYODIDE_VERSION = "314.0.8"
ORT_VERSION = "1.31.1"

# ソースの置き場所（AGPL のため、使う人がソースを手に入れられる所）。決まったらここを書き換える（ここ 1 か所だけ）
SOURCE_URL = "https://github.com/SasakiHouse/mjcoach"

# ワーカーの中の Python が使う mjcoach のモジュール（websession が読み込む物。agents・server・llm・replay・review_log は使わない）
MJCOACH = ["__init__", "coach", "facts", "game", "kyoku", "legal", "scoring", "session_core", "settings", "table",
           "tiles", "view", "websession"]
WEB = ["app.js", "style.css", "phone.css", "phone.js", "icon.png"]
MOBILE_WEB = ["mjworker.js", "mjcore.js", "mjcore.wasm", "mjinfer.js", "mjoffline.js"]
# (元の名前, 置く名前)
PYODIDE_FILES = [("pyodide.mjs", "pyodide.esm.js"), ("pyodide.asm.mjs", "pyodide.asm.js"),
                 ("pyodide.asm.wasm", "pyodide.asm.wasm"), ("python_stdlib.zip", "python_stdlib.zip"),
                 ("pyodide-lock.json", "pyodide-lock.json")]
ORT_FILES = [("ort.wasm.min.mjs", "ort.wasm.min.js"), ("ort-wasm-simd-threaded.mjs", "ort-wasm-simd-threaded.js"),
             ("ort-wasm-simd-threaded.wasm", "ort-wasm-simd-threaded.wasm")]
# 画面が使う牌の絵（app.js の tileFile と同じ名前。Back・Blank・Front は使っていない）
TILES = ([f"{s}{n}" for s in ("Man", "Pin", "Sou") for n in range(1, 10)] + [f"{s}5-Dora" for s in ("Man", "Pin", "Sou")]
         + ["Ton", "Nan", "Shaa", "Pei", "Haku", "Hatsu", "Chun"])

MJ_LOCAL_TAG = ("<!-- スマホ単体版（scripts/build_mobile.py が足した）: サーバーではなく、ページの中のワーカーで動かす -->\n"
                "<script>window.MJ_LOCAL = true</script>\n")
# オフラインの準備（サービスワーカーの登録と、左上の小さい表示）。app.js より前に読む
OFFLINE_TAG = '<script src="mjoffline.js"></script>\n'
# スマホ単体版では使えない設定を隠す（ローカル LLM = PC の Ollama につなぐ物。スマホの中には無い）
LOCAL_STYLE = ("<!-- スマホ単体版（scripts/build_mobile.py が足した）: ここでは使えない設定（ローカル LLM）を隠す -->\n"
               "<style>.field:has(#set-llm) { display: none; }</style>\n")


def log(msg: str) -> None:
    print(msg, flush=True)


# ---------------------------------------------------------------- 元のファイル
def check_sources() -> None:
    missing: list[tuple[str, str]] = []
    how_model = ("Mortal のモデルを ONNX にした物。作り方: _cache\\mobile-spike\\venv\\Scripts\\python.exe "
                 "mobile\\tools\\export_onnx.py（torch・onnx・onnxruntime が入った Python で。"
                 "models\\mortal-582500\\mortal_582500.pth から作り、元と同じ答えかも確かめる）")
    how_ort = (f"npm の onnxruntime-web {ORT_VERSION} の tgz "
               f"（https://registry.npmjs.org/onnxruntime-web/-/onnxruntime-web-{ORT_VERSION}.tgz）を落として "
               "_cache\\mobile-spike\\web\\ に展開（package\\dist\\ ができる）")
    how_pyodide = (f"npm の pyodide {PYODIDE_VERSION} の tgz "
                   f"（https://registry.npmjs.org/pyodide/-/pyodide-{PYODIDE_VERSION}.tgz。_cache\\mobile-spike\\dl に"
                   "落とした物がある）を展開して、package\\ の中身を _cache\\mobile-spike\\web\\pyodide\\ に置く")
    for name, _ in PYODIDE_FILES:
        if not (PYODIDE / name).exists():
            missing.append((str(PYODIDE / name), how_pyodide))
    for name, _ in ORT_FILES:
        if not (ORT_DIST / name).exists():
            missing.append((str(ORT_DIST / name), how_ort))
    if not MODEL.exists():
        missing.append((str(MODEL), how_model))
    for name in MOBILE_WEB:
        p = PROJ / "mobile" / "web" / name
        if not p.exists():
            how = ("powershell -ExecutionPolicy Bypass -File mobile\\mjcore\\build.ps1 で作る" if name == "mjcore.wasm"
                   else "リポジトリの mobile\\web\\ にあるはずの物")
            missing.append((str(p), how))
    for name in WEB + ["index.html"]:
        if not (PROJ / "web" / name).exists():
            missing.append((str(PROJ / "web" / name), "リポジトリの web\\ にあるはずの物"))
    for t in TILES:
        if not (PROJ / "web" / "tiles" / f"{t}.svg").exists():
            missing.append((str(PROJ / "web" / "tiles" / f"{t}.svg"), "リポジトリの web\\tiles\\ にあるはずの物"))
    for m in MJCOACH:
        if not (PROJ / "mjcoach" / f"{m}.py").exists():
            missing.append((str(PROJ / "mjcoach" / f"{m}.py"), "リポジトリの mjcoach\\ にあるはずの物"))
    if not (SITE / "mahjong" / "__init__.py").exists():
        missing.append((str(SITE / "mahjong"), "PyPI の mahjong（.venv に入っているはず。pip install mahjong==2.3.0）"))
    for p in [PROJ / "mobile" / "py" / "mjglue.py", PROJ / "mobile" / "py" / "libriichi" / "__init__.py",
              PROJ / "mobile" / "py" / "libriichi" / "state.py", PROJ / "vendor" / "Mortal" / "LICENSE",
              PROJ / "vendor" / "riichi-mahjong-tiles" / "LICENSE.md"]:
        if not p.exists():
            missing.append((str(p), "リポジトリ（vendor は README.md の出どころの表）"))
    if missing:
        log("元のファイルが足りないので止めます:")
        for p, how in missing:
            log(f"  無い: {p}")
            log(f"        取り方: {how}")
        sys.exit(1)
    # 版を確かめる（違う版を入れた時に気付くように）
    pv = json.loads((PYODIDE / "package.json").read_text(encoding="utf-8")).get("version") \
        if (PYODIDE / "package.json").exists() else None
    ov = json.loads((ORT_DIST.parent / "package.json").read_text(encoding="utf-8")).get("version") \
        if (ORT_DIST.parent / "package.json").exists() else None
    if pv != PYODIDE_VERSION or ov != ORT_VERSION:
        log(f"版が違います: Pyodide {pv}（{PYODIDE_VERSION} のはず）・onnxruntime-web {ov}（{ORT_VERSION} のはず）。"
            "新しい版を使うなら、このファイルの PYODIDE_VERSION・ORT_VERSION と mjworker.js を見直してから")
        sys.exit(1)


# ---------------------------------------------------------------- 中身
def copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)


def make_index() -> None:
    html = (PROJ / "web" / "index.html").read_text(encoding="utf-8")
    anchor = '<script src="app.js"></script>'
    if html.count(anchor) != 1:
        sys.exit(f"web\\index.html に {anchor} が 1 つだけあるはず（{html.count(anchor)} 個）")
    head = "</head>"
    if html.count(head) != 1:
        sys.exit(f"web\\index.html に {head} が 1 つだけあるはず（{html.count(head)} 個）")
    html = html.replace(head, mobile_pwa.HEAD_TAGS + LOCAL_STYLE + head)
    html = html.replace(anchor, MJ_LOCAL_TAG + OFFLINE_TAG + anchor)
    (OUT / "index.html").write_text(html, encoding="utf-8", newline="\n")


def make_app_zip() -> int:
    """mjapp.zip（ワーカーが /srv/mj/app に広げる Python の中身）。日時は固定（同じ中身なら同じ zip）。"""
    files: list[tuple[Path, str]] = []
    for m in MJCOACH:
        files.append((PROJ / "mjcoach" / f"{m}.py", f"mjcoach/{m}.py"))
    for f in sorted((SITE / "mahjong").rglob("*")):
        if f.is_file() and "__pycache__" not in f.parts and f.suffix in (".py", ".typed"):
            files.append((f, f.relative_to(SITE).as_posix()))
    for f in sorted((PROJ / "mobile" / "py" / "libriichi").glob("*.py")):
        files.append((f, f"libriichi/{f.name}"))
    files.append((PROJ / "mobile" / "py" / "mjglue.py", "mjglue.py"))
    out = OUT / "mjapp.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for src, arc in files:
            info = zipfile.ZipInfo(arc, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, src.read_bytes())
    return len(files)


def text_file(path: Path, text: str) -> None:
    """ブラウザでもメモ帳でも読めるように、BOM つきの UTF-8 で書く（改行は LF のまま）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))


def mortal_commit() -> str:
    head = PROJ / "vendor" / "Mortal" / ".git" / "HEAD"
    try:
        ref = head.read_text(encoding="utf-8").strip()
        if ref.startswith("ref:"):
            return (PROJ / "vendor" / "Mortal" / ".git" / ref.split()[1]).read_text(encoding="utf-8").strip()
        return ref
    except OSError:
        return "0cff2b52982be5b1163aa9a62fb01f03ce91e0d2"


def mpl_text() -> str | None:
    """MPL-2.0 の全文（Pyodide のライセンス）。この PC にある物から取る（ネットからは取らない）。"""
    for p in sorted(SITE.glob("*.dist-info/licenses/LICENSE")):
        t = p.read_text(encoding="utf-8", errors="replace")
        k = t.find("Mozilla Public License Version 2.0\n==================================")
        if k >= 0:
            end = t.find("Exhibit B - \"Incompatible With Secondary Licenses\" Notice", k)
            if end >= 0:
                end = t.find("\n\n", t.find("Mozilla Public License, v. 2.0.", end))
                return t[k:end if end > 0 else len(t)].rstrip() + "\n"
    return None


def python_license() -> str | None:
    """CPython のライセンス（Pyodide の中の Python の標準ライブラリ）。この PC の Python に入っている全文。"""
    base = Path(sys.base_prefix) / "LICENSE.txt"
    return base.read_text(encoding="utf-8", errors="replace") if base.exists() else None


MIT_ORT = """\
MIT License

Copyright (c) Microsoft Corporation. All rights reserved.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

NOTICE = """\
このページ（麻雀コーチのスマホ版）に入っているものと、それぞれのライセンス

■ このページ全体
麻雀 AI「Mortal」（AGPL-3.0-or-later）を組み込んで動きます。
そのため、使う人は AGPL-3.0 の条件で、このページを使い、直し、ほかの人に渡すことができます。
無保証です。

■ ソースコード
{source_url}
  - 卓・コーチ・理由（Python）: mjcoach\\（このページでは mjapp.zip に入れて、ブラウザの中の Python で動かす）
  - 画面: web\\（このページの app.js・style.css・phone.css・phone.js・index.html はそのまま読めます）
  - ブラウザの中で動かす部分: mobile\\web\\（mjworker.js・mjcore.js・mjinfer.js。このページにも同じ物）、
    mobile\\py\\（mjglue.py と libriichi の代わり）
  - Mortal のルールと打ち手（mjcore.wasm）の Rust のソース: mobile\\mjcore\\（作り方は mobile\\mjcore\\build.ps1、
    元のコードとの違いは mobile\\mjcore\\NOTICE.md）
  - 配る形にまとめる手順: scripts\\build_mobile.py

■ Mortal（mjcore.wasm の元）
  作者: Equim-chan    https://github.com/Equim-chan/Mortal
  コミット: {commit}
  ライセンス: AGPL-3.0-or-later（licenses\\AGPL-3.0.txt）
  mjcore.wasm は、Mortal の libriichi（Rust）を Python との受け渡し（pyo3）なしで WebAssembly にした物です。
  判定・数え方・局面の数字・手の選び方は元のコードのままです（違いは mobile\\mjcore\\NOTICE.md）。

■ モデル（mortal.onnx）
  元: mortal-582500    https://huggingface.co/Yuchen1457/mortal-582500
  ライセンス: AGPL-3.0-or-later（licenses\\mortal-582500-README.md、licenses\\AGPL-3.0.txt）
  元のモデル（PyTorch）を ONNX の形に変えた物です（中の数は同じ。変え方は torch.onnx.export、opset 18）。

■ Pyodide {pyodide_version}（ブラウザの中の Python。pyodide\\）
  https://github.com/pyodide/pyodide
  ライセンス: MPL-2.0（licenses\\MPL-2.0.txt）
  中身は変えていません。ファイルの名前だけ変えています（pyodide.mjs → pyodide.esm.js、pyodide.asm.mjs → pyodide.asm.js）。
  中に入っている Python {cpython}（CPython）の標準ライブラリ: PSF License（licenses\\Python-LICENSE.txt）
  pyodide.asm.wasm には、CPython が使う小さなライブラリ（圧縮などの C のライブラリ）も入っています。
  それぞれのライセンスは Pyodide と CPython のリポジトリにあります。

■ onnxruntime-web {ort_version}（モデルの推論。ort\\）
  https://github.com/microsoft/onnxruntime
  ライセンス: MIT（licenses\\onnxruntime-LICENSE.txt）
  中身は変えていません。ファイルの名前だけ変えています（.mjs → .js）。
  中に入っているほかのライブラリのお知らせは、onnxruntime のリポジトリの ThirdPartyNotices.txt にあります。

■ mahjong {mahjong_version}（点数とシャンテン数の計算。mjapp.zip の mahjong\\）
  https://github.com/MahjongRepository/mahjong
  ライセンス: MIT（licenses\\mahjong-LICENSE.txt）

■ 牌の絵（tiles\\）
  FluffyStuff/riichi-mahjong-tiles    https://github.com/FluffyStuff/riichi-mahjong-tiles
  ライセンス: CC0（licenses\\riichi-mahjong-tiles-LICENSE.md）
"""


def make_licenses() -> list[str]:
    lic = OUT / "licenses"
    lic.mkdir(parents=True)
    notes: list[str] = []
    copy(PROJ / "vendor" / "Mortal" / "LICENSE", lic / "AGPL-3.0.txt")
    copy(PROJ / "vendor" / "riichi-mahjong-tiles" / "LICENSE.md", lic / "riichi-mahjong-tiles-LICENSE.md")
    readme = PROJ / "models" / "mortal-582500" / "README.md"
    if readme.exists():
        copy(readme, lic / "mortal-582500-README.md")
    else:
        notes.append("models\\mortal-582500\\README.md が無いので、モデルの README を入れていない")
    mj_dist = sorted(SITE.glob("mahjong-*.dist-info"))
    mj_version = mj_dist[-1].name.removesuffix(".dist-info").split("-")[1] if mj_dist else "?"
    mj_lic = [p for d in mj_dist for p in d.glob("licenses/*") if p.is_file()]
    if mj_lic:
        copy(mj_lic[0], lic / "mahjong-LICENSE.txt")
    else:
        notes.append("mahjong のライセンスのファイルが見つからない")
    mpl = mpl_text()
    if mpl:
        text_file(lic / "MPL-2.0.txt", mpl)
    else:
        notes.append("MPL-2.0 の全文がこの PC に見つからない（licenses\\MPL-2.0.txt を入れていない）")
    pyl = python_license()
    if pyl:
        text_file(lic / "Python-LICENSE.txt",
                  "（この全文は、このページを作った PC の Python に入っていた物。条文は Pyodide の中の Python と同じ"
                  "PSF License Version 2。版ごとの全文は https://docs.python.org/3/license.html）\n\n" + pyl)
    else:
        notes.append("Python の LICENSE.txt が見つからない")
    text_file(lic / "onnxruntime-LICENSE.txt", MIT_ORT)
    text_file(lic / "お知らせ.txt", NOTICE.format(
        source_url=SOURCE_URL, commit=mortal_commit(), pyodide_version=PYODIDE_VERSION, ort_version=ORT_VERSION,
        cpython=pyodide_python(), mahjong_version=mj_version))
    return notes


def pyodide_python() -> str:
    try:
        lock = json.loads((PYODIDE / "pyodide-lock.json").read_text(encoding="utf-8"))
        return str(lock.get("info", {}).get("python", "3.14"))
    except (OSError, ValueError):
        return "3.14"


# ---------------------------------------------------------------- 大きさ
def sizes() -> None:
    rows = []
    for f in sorted(OUT.rglob("*")):
        if f.is_file():
            data = f.read_bytes()
            rows.append((f.relative_to(OUT).as_posix(), len(data), len(gzip.compress(data, compresslevel=6))))
    total = sum(r[1] for r in rows)
    total_gz = sum(r[2] for r in rows)
    log("")
    log(f"{'ファイル':<44} {'大きさ':>12} {'gzip の目安':>12}")
    for name, n, gz in rows:
        log(f"{name:<44} {n:>12,} {gz:>12,}")
    log(f"{'全部（' + str(len(rows)) + ' 個）':<42} {total:>12,} {total_gz:>12,}")
    log(f"  = {total / 1048576:.1f} MB（gzip で送ると約 {total_gz / 1048576:.1f} MB）")
    log("大きい順に 5 つ: " + "、".join(f"{n} {s / 1048576:.1f} MB" for n, s, _ in sorted(rows, key=lambda r: -r[1])[:5]))


def main() -> None:
    t0 = time.time()
    check_sources()
    if OUT.exists():
        assert OUT.resolve().parent == (PROJ / "dist").resolve(), OUT
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    make_index()
    for name in WEB:
        copy(PROJ / "web" / name, OUT / name)
    for t in TILES:
        copy(PROJ / "web" / "tiles" / f"{t}.svg", OUT / "tiles" / f"{t}.svg")
    for name in MOBILE_WEB:
        copy(PROJ / "mobile" / "web" / name, OUT / name)
    for src, dst in PYODIDE_FILES:
        copy(PYODIDE / src, OUT / "pyodide" / dst)
    for src, dst in ORT_FILES:
        copy(ORT_DIST / src, OUT / "ort" / dst)
    copy(MODEL, OUT / "mortal.onnx")
    n = make_app_zip()
    notes = make_licenses()
    mobile_pwa.make_icons(OUT)
    mobile_pwa.write_manifest(OUT)
    # sw.js はいちばん最後（ここまでに置いた全部のファイルの名前と中身の印を埋めるため）
    version, cached = mobile_pwa.write_sw(OUT)
    log(f"dist\\mobile を作りました（{time.time() - t0:.1f} 秒）。mjapp.zip は {n} ファイル。"
        f"オフライン用にしまうファイル {cached} 個、版 {version}")
    for x in notes:
        log("  注意: " + x)
    sizes()


if __name__ == "__main__":
    main()
