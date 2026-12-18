"""配布用の一式を作る（別のパソコンに渡して、何も入れずにそのまま動く形）。

できるもの:
  dist\\麻雀コーチ\\      … フォルダごと渡せば動く一式（Python も中に入っている）
  dist\\麻雀コーチ.zip    … 上を 1 つにまとめたもの

使い方（プロジェクトのフォルダで）:
  . .\\scripts\\env.ps1
  python scripts\\build_dist.py             # 作る（数分）
  python scripts\\build_dist.py --no-zip    # フォルダだけ（zip を作らない）

作った後の確認:  powershell -ExecutionPolicy Bypass -File scripts\\dist_check.ps1

中身の決まり:
  - Python は python.org の埋め込み用（embeddable）。探す場所は runtime\\python313._pth に書く
    （この形の Python は環境変数 PYTHON* を読まない。UTF-8 は引数 -X utf8 で渡している）
  - ライブラリは .venv の site-packages を写す。開発にしか使わないもの（SKIP_DISTS）は除く
  - Visual C++ のランタイムも runtime\\ に入れる（入っていないパソコンでも libmikiri_c.dll・libriichi.pyd が動くように）
  - 個人のもの（牌譜・設定・記録・CLAUDE.md・テスト）は入れない
  - Mortal は AGPL なので、ソース一式（vendor\\Mortal。.git と target は除く）とライセンスを必ず入れる
    （AI は Miai に変えたが、ルールの判定に Mortal の libriichi を使っている）
  - Miai: vendor\\mikiri（Mikiri の libmikiri_c.dll・mikiri.json・LICENSE）と models\\miai-2612（重みと MODEL-LICENSE.txt）
  - PyTorch は使わなくなったので入れない（Mortal のモデルを動かさない）
"""
from __future__ import annotations

import platform
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

PROJ = Path(__file__).resolve().parents[1]
APP = "麻雀コーチ"
DIST = PROJ / "dist"
OUT = DIST / APP
ZIP_PATH = DIST / f"{APP}.zip"
CACHE = PROJ / "_cache" / "dist"
SITE = PROJ / ".venv" / "Lib" / "site-packages"

PY_VER = platform.python_version()                       # .venv と同じ版の Python を同梱する
PY_TAG = f"python{sys.version_info.major}{sys.version_info.minor}"   # python313
EMBED_NAME = f"python-{PY_VER}-embed-amd64.zip"
EMBED_URL = f"https://www.python.org/ftp/python/{PY_VER}/{EMBED_NAME}"

# 開発にしか使わないもの（画面の自動確認・テスト・pip）。配布には入れない
# PyTorch も入れない（Miai は Mikiri の DLL で動くので要らない。.venv に残っていても配らない）
SKIP_DISTS = {"playwright", "greenlet", "pytest", "pluggy", "iniconfig", "pip", "pygments", "torch"}
SKIP_TOP = {"playwright", "greenlet", "pytest", "_pytest", "pluggy", "iniconfig", "pip", "pygments", "py.py",
            "torch", "torchgen", "functorch"}

# Visual C++ のランタイム（あるものだけ写す）
VC_DLLS = [
    "msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "msvcp140_atomic_wait.dll", "msvcp140_codecvt_ids.dll",
    "vcruntime140.dll", "vcruntime140_1.dll", "vcruntime140_threads.dll", "concrt140.dll", "vcomp140.dll",
]

README = """\
麻雀コーチ（麻雀 AI「Miai」3 体と打って、その場で指摘をもらう練習ツール）
作成日: {date}

■ 使い方
1. このフォルダを、まるごと好きな場所に置きます（ドキュメントやデスクトップなど）。
   ZIP で受け取った時は、先に ZIP を右クリックして「すべて展開」をしてください。
2. 「麻雀コーチ.exe」をダブルクリックします。
   初めての起動は、1 分ほどかかることがあります（2 回目からは数秒です）。
3. ウィンドウを閉じると終わります。

■ 動くパソコン
- Windows 10 / 11（64 ビット）
- メモリ 8GB 以上（めやす。対局中は 2GB ほど使います）
- グラフィックボードは要りません（AI は CPU で動きます）
- インストールするものはありません。ネットにもつなぎません。
- 画面は Microsoft Edge で開きます（Windows に最初から入っています）。

■ 「Windows によって PC が保護されました」と出た時
「詳細情報」→「実行」を押してください（署名のない自作ソフトなので出ます）。

■ うまく動かない時
- フォルダの中身を一部だけ移すと動きません。フォルダごと移してください。
- Program Files のような書き込めない場所では動きません。
- 記録は logs\\server.log に残ります。

■ 自分のデータ
- 対局の牌譜（Mjai 形式）: logs\\games
- 設定: config\\settings.json
このフォルダの外には何も書きません。消す時は、フォルダごと消せば終わりです。

■ LLM の解説（任意）
設定にある「LLM の解説」は、このパソコンに Ollama を入れて起動し、モデル gemma4:12b を
入れてある時だけ使えます。入れなくても、ほかの機能は全部使えます。

■ ライセンス
licenses\\お知らせ.txt を読んでください。
"""

NOTICE = """\
このフォルダに入っているものと、それぞれのライセンス

■ このツール全体
ルールの判定に Mortal の libriichi（AGPL-3.0-or-later）を組み込んで動きます。
そのため、受け取った人は AGPL-3.0 の条件で、このツールを使い、直し、ほかの人に渡すことができます。
ただし、麻雀 AI「Miai」の重み（models\\miai-2612\\riichi-4p-2612.safetensors）だけは AGPL ではなく、
Miai Model License 1.0（models\\miai-2612\\MODEL-LICENSE.txt）の条件で配っています。
ほかの人に渡す時は、このフォルダをまるごと（ソースコードとこのお知らせを含めて）渡してください。
無保証です。

ソースコードは、このフォルダに全部入っています。
  - 卓・コーチ・画面: mjcoach\\ と web\\（Python と JavaScript。そのまま読めます）
  - 起動用の exe: launcher\\MahjongCoach.cs
    （Windows に入っている csc.exe でビルド。引数は
      /target:winexe /win32icon:launcher\\app.ico
      /r:System.Windows.Forms.dll /r:System.Management.dll /r:System.Drawing.dll）
  - Mortal: vendor\\Mortal\\（取ってきたままで、書き換えていません）
  - Miai とのつなぎ: mjcoach\\miai.py

■ 麻雀 AI「Miai」（対戦相手とコーチ）
  Miai Mahjong by nanomena    https://riichi.miai.moe/
  重み: models\\miai-2612\\riichi-4p-2612.safetensors（四人麻雀用、v2612。中身は変えていません）
    配布元: https://github.com/nanomena/mikiri/releases/tag/v2612
  ライセンス: Miai Model License 1.0（models\\miai-2612\\MODEL-LICENSE.txt）  Copyright (c) 2026 nanomena
  作者は、人どうしのオンライン対局の最中にリアルタイムの補助として使わないよう求めています。
  このツールは、ボット相手の練習と、終わった対局の振り返りにだけ Miai を使います。

■ Mikiri v2612（Miai の推論エンジン。vendor\\mikiri\\）
  https://github.com/nanomena/mikiri
  ライセンス: MIT（vendor\\mikiri\\LICENSE）
  libmikiri_c.dll は、公式の Mikiri-2612-win-x64.zip の中身そのままです。
  mikiri.json は公式の物に、打ち方のモードで使うボット T（[3, 9, 3, 1]）と S（[1, 1, 1, 12]）を足したものです。

■ Mortal
  作者: Equim-chan    https://github.com/Equim-chan/Mortal
  コミット: {commit}
  ライセンス: AGPL-3.0-or-later（vendor\\Mortal\\LICENSE）
  vendor\\Mortal\\mortal\\libriichi.pyd は、vendor\\Mortal\\libriichi を
  「cargo build -p libriichi --lib --release」でビルドしたもの（riichi.dll）の名前を変えたものです。
  このツールでは、合法手・シャンテン数などのルールの判定にだけ使います（Mortal のモデルは入っていません）。

■ 牌の絵
  FluffyStuff/riichi-mahjong-tiles    https://github.com/FluffyStuff/riichi-mahjong-tiles
  ライセンス: CC0（licenses\\riichi-mahjong-tiles-LICENSE.md）

■ Python とライブラリ
  Python {py_ver}（runtime\\LICENSE.txt）
  FastAPI・uvicorn・mahjong ほか
    （runtime\\Lib\\site-packages\\ の各 *.dist-info フォルダに、それぞれのライセンスがあります）
  Microsoft Visual C++ のランタイム {vc_ver}
    （runtime\\ の msvcp140*.dll・vcruntime140*.dll ほか。Microsoft の再頒布可能ファイル）
"""


def log(msg: str) -> None:
    print(msg, flush=True)


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **kw)


def ps(command: str) -> str:
    r = run(["powershell", "-NoProfile", "-Command", command])
    return (r.stdout or "").strip()


def no_cache(_dir: str, names: list[str]) -> list[str]:
    return [n for n in names if n == "__pycache__" or n.endswith((".pyc", ".pyo"))]


def dir_size(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


# ---------------------------------------------------------------- 各部品

def fresh_out() -> None:
    assert OUT.parent == DIST and OUT.name == APP, OUT   # 消すのは dist\麻雀コーチ だけ
    if OUT.exists():
        try:
            shutil.rmtree(OUT)
        except OSError as ex:
            sys.exit(f"前の一式を消せません（そこから麻雀コーチを動かしていませんか）: {ex}")
    OUT.mkdir(parents=True)


def add_python() -> None:
    """python.org の埋め込み用 Python を runtime\\ に置く。"""
    CACHE.mkdir(parents=True, exist_ok=True)
    zpath = CACHE / EMBED_NAME
    if not zpath.exists():
        log(f"  ダウンロード: {EMBED_URL}")
        tmp = zpath.with_suffix(".part")
        with urllib.request.urlopen(EMBED_URL, timeout=120) as r, open(tmp, "wb") as f:
            shutil.copyfileobj(r, f)
        tmp.replace(zpath)
    rt = OUT / "runtime"
    with zipfile.ZipFile(zpath) as z:
        z.extractall(rt)
    # 本物の Python かどうかを、電子署名で確かめる
    sig = ps(f"$s = Get-AuthenticodeSignature -LiteralPath '{rt / 'python.exe'}'; $s.Status.ToString() + '|' + $s.SignerCertificate.Subject")
    if not sig.startswith("Valid|") or "Python Software Foundation" not in sig:
        sys.exit(f"同梱する Python の署名を確かめられません: {sig}")
    log(f"  Python {PY_VER}（署名: Python Software Foundation、有効）")

    # 探す場所。この形の Python は、ここに書いた所しか見ない（スクリプトのある所や今いる所も見ない）
    pth = rt / f"{PY_TAG}._pth"
    pth.write_text(
        f"{PY_TAG}.zip\n"
        ".\n"
        "Lib\\site-packages\n"
        "..\\vendor\\Mortal\\mortal\n"     # libriichi.pyd を読めるように
        "..\n",                            # mjcoach（python -m mjcoach.server）
        encoding="ascii",
    )


def add_vc_runtime() -> str:
    """Visual C++ のランタイムを runtime\\ に置く。このパソコンで実際に使っているもの（System32）を写す。"""
    import os

    sources = [Path(os.environ.get("WINDIR", r"C:\Windows")) / "System32"]
    sources += sorted(Path(r"C:\Program Files\Microsoft Visual Studio\2022").glob(r"*\VC\Redist\MSVC\*\x64\Microsoft.VC143.CRT"),
                      reverse=True)
    src = next((s for s in sources if (s / "msvcp140.dll").exists()), None)
    if src is None:
        sys.exit("Visual C++ のランタイム（msvcp140.dll）が見つかりません")
    rt = OUT / "runtime"
    copied = []
    for name in VC_DLLS:
        if (src / name).exists():
            shutil.copy2(src / name, rt / name)
            copied.append(name)
    ver = ps(f"(Get-Item -LiteralPath '{src / 'msvcp140.dll'}').VersionInfo.FileVersion")
    log(f"  Visual C++ ランタイム {ver}（{len(copied)} 個、{src} から）")
    return ver


def add_site_packages() -> None:
    dst = OUT / "runtime" / "Lib" / "site-packages"

    def ignore(d: str, names: list[str]) -> list[str]:
        p = Path(d)
        out = set(no_cache(d, names))
        if p == SITE:
            for n in names:
                if n in SKIP_TOP:
                    out.add(n)
                m = re.match(r"(.+?)-\d[^-]*\.dist-info$", n)
                if m and m.group(1).lower().replace("_", "-") in SKIP_DISTS:
                    out.add(n)
        if p == SITE / "torch":
            out.add("include")                     # C++ のヘッダー（動かすのには要らない）
        if p == SITE / "torch" / "lib":
            out.update(n for n in names if n.endswith(".lib"))   # リンク用（動かすのには要らない）
        return sorted(out)

    shutil.copytree(SITE, dst, ignore=ignore)


def add_app() -> str:
    shutil.copytree(PROJ / "mjcoach", OUT / "mjcoach", ignore=no_cache)
    shutil.copytree(PROJ / "web", OUT / "web")
    (OUT / "config").mkdir()
    # Miai: 重み（とライセンス）と Mikiri の DLL。models には Mortal の重みが残っていることがあるので、miai-2612 だけ
    for p in (PROJ / "models" / "miai-2612" / "riichi-4p-2612.safetensors", PROJ / "models" / "miai-2612" / "MODEL-LICENSE.txt",
              PROJ / "vendor" / "mikiri" / "libmikiri_c.dll", PROJ / "vendor" / "mikiri" / "mikiri.json",
              PROJ / "vendor" / "mikiri" / "LICENSE"):
        if not p.exists():
            sys.exit(f"{p} がありません（README.md の「Miai の取り方」）")
    shutil.copytree(PROJ / "models" / "miai-2612", OUT / "models" / "miai-2612")
    shutil.copytree(PROJ / "vendor" / "mikiri", OUT / "vendor" / "mikiri", ignore=no_cache)
    # 打ち方のモードで使うボット（T・S）を足しておく（起動時にも足すが、書けない場所に置かれた時のため）
    sys.path.insert(0, str(PROJ))
    from mjcoach.play_modes import ensure_bot_config
    ensure_bot_config(OUT / "vendor" / "mikiri" / "mikiri.json")

    mortal = PROJ / "vendor" / "Mortal"

    def ignore_mortal(d: str, names: list[str]) -> list[str]:
        out = set(no_cache(d, names))
        if Path(d) == mortal:
            out.update({".git", "target"})
        return sorted(out)

    shutil.copytree(mortal, OUT / "vendor" / "Mortal", ignore=ignore_mortal)
    if not (OUT / "vendor" / "Mortal" / "mortal" / "libriichi.pyd").exists():
        sys.exit("libriichi.pyd がありません（先に Mortal をビルドする）")
    commit = run(["git", "-C", str(mortal), "rev-parse", "HEAD"]).stdout.strip()
    dirty = run(["git", "-C", str(mortal), "status", "--short"]).stdout.strip()
    if dirty:
        sys.exit(f"vendor\\Mortal が取ってきたままではありません:\n{dirty}")

    (OUT / "launcher").mkdir()
    for n in ("MahjongCoach.cs", "app.ico"):
        shutil.copy2(PROJ / "launcher" / n, OUT / "launcher" / n)
    return commit


def add_launcher() -> None:
    r = run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(PROJ / "scripts" / "build_exe.ps1"),
             "-OutDir", str(OUT)])
    if r.returncode != 0 or not (OUT / f"{APP}.exe").exists():
        sys.exit(f"exe を作れません:\n{r.stdout}\n{r.stderr}")


def add_texts(commit: str, vc_ver: str) -> None:
    lic = OUT / "licenses"
    lic.mkdir()
    shutil.copy2(PROJ / "vendor" / "riichi-mahjong-tiles" / "LICENSE.md", lic / "riichi-mahjong-tiles-LICENSE.md")
    shutil.copy2(PROJ / "vendor" / "Mortal" / "LICENSE", lic / "Mortal-LICENSE-AGPL-3.0.txt")

    def write(path: Path, text: str) -> None:
        # メモ帳で必ず読めるように、BOM つきの UTF-8 と Windows の改行で書く
        path.write_bytes(b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode("utf-8"))

    write(lic / "お知らせ.txt", NOTICE.format(commit=commit, py_ver=PY_VER, vc_ver=vc_ver))
    write(OUT / "はじめに.txt", README.format(date=time.strftime("%Y-%m-%d")))


def precompile() -> None:
    """ライブラリを先にコンパイルしておく（初めての起動を速くする）。

    unchecked-hash: 元の .py の日時を見ないので、zip で運んで日時がずれても作り直しにならない。
    対象は site-packages だけ。mjcoach と Mortal は、後から直した時にそのまま効くようにコンパイルしない。
    """
    py = OUT / "runtime" / "python.exe"
    site = OUT / "runtime" / "Lib" / "site-packages"
    r = run([str(py), "-X", "utf8", "-m", "compileall", "-q", "-j", "0", "--invalidation-mode", "unchecked-hash",
             "-s", str(OUT), "-p", ".", str(site)])
    n = sum(1 for _ in site.rglob("*.pyc"))
    # compileall は、文法の古いテスト用ファイルなどで 1 を返すことがある。数だけ確かめる
    if n < 1000:
        sys.exit(f"コンパイルに失敗しました（{n} 個）:\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}")
    log(f"  コンパイル済み {n} 個")


def smoke_test() -> None:
    """同梱の Python だけで、必要なものが読み込めるか（このパソコンの Python や .venv を見せない）。"""
    import os

    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PYTHON", "VIRTUAL_ENV", "MJ_", "CARGO", "RUSTUP"))}
    windir = env.get("WINDIR", r"C:\Windows")
    env["PATH"] = f"{windir}\\System32;{windir}"
    code = (
        "import sys, torch, numpy, fastapi, uvicorn, mahjong, toml, websockets\n"
        "import mjcoach.server, libriichi\n"
        "from libriichi.state import PlayerState\n"
        "bad = [p for p in sys.path if 'site-packages' in p and 'runtime' not in p]\n"
        "assert not bad, bad\n"
        "assert sys.flags.utf8_mode == 1\n"
        "print('ok', sys.version.split()[0], 'torch', torch.__version__, 'threads', torch.get_num_threads())\n"
        "print('libriichi', libriichi.__file__)\n"
    )
    # -B: ここで mjcoach の __pycache__ を作らない（このパソコンの場所が中に書かれてしまうので）
    r = run([str(OUT / "runtime" / "python.exe"), "-X", "utf8", "-B", "-c", code], cwd=str(OUT), env=env, timeout=600)
    if r.returncode != 0:
        sys.exit(f"同梱の Python で読み込めません:\n{r.stdout}\n{r.stderr}")
    for line in r.stdout.strip().splitlines():
        log("  " + line)
    if r.stderr.strip():
        log("  （警告）" + r.stderr.strip()[-600:])


def leak_check() -> list[str]:
    """このパソコンのユーザー名や場所が、中に残っていないか。"""
    import os

    user = os.environ.get("USERNAME", "")
    needles = [("\\Users\\" + user).encode("utf-8").lower(), ("/Users/" + user).encode("utf-8").lower()] if user else []
    hits = []
    for f in OUT.rglob("*"):
        if not f.is_file():
            continue
        data = f.read_bytes().lower()
        if any(n in data for n in needles) or any(n.decode().encode("utf-16-le") in data for n in needles):
            hits.append(str(f.relative_to(OUT)))
    return hits


def make_zip() -> None:
    if ZIP_PATH.exists():
        ZIP_PATH.unlink()
    files = [f for f in OUT.rglob("*") if f.is_file()]
    with zipfile.ZipFile(ZIP_PATH, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for f in files:
            z.write(f, Path(APP) / f.relative_to(OUT))
    log(f"  {len(files)} 個のファイル")


def main() -> None:
    t0 = time.perf_counter()
    no_zip = "--no-zip" in sys.argv
    log(f"配布用の一式を作ります: {OUT}")
    fresh_out()
    log("1/8 Python")
    add_python()
    vc_ver = add_vc_runtime()
    log("2/8 ライブラリ（数分かかります）")
    add_site_packages()
    log("3/8 本体・モデル・Mortal")
    commit = add_app()
    log("4/8 起動用の exe")
    add_launcher()
    log("5/8 説明とライセンス")
    add_texts(commit, vc_ver)
    log("6/8 先にコンパイル")
    precompile()
    log("7/8 同梱の Python で読み込めるか")
    smoke_test()
    hits = leak_check()
    if hits:
        log(f"  このパソコンのユーザー名を含むファイル: {len(hits)} 個")
        for h in hits[:12]:
            log("    " + h)
    else:
        log("  このパソコンのユーザー名を含むファイル: なし")
    size = dir_size(OUT)
    if no_zip:
        log("8/8 zip は作りません（--no-zip）")
    else:
        log("8/8 zip にまとめる")
        make_zip()
    log("")
    log(f"できました（{time.perf_counter() - t0:.0f} 秒）")
    log(f"  フォルダ: {OUT}  （{size / 1e6:.0f} MB）")
    if not no_zip:
        log(f"  zip    : {ZIP_PATH}  （{ZIP_PATH.stat().st_size / 1e6:.0f} MB）")


if __name__ == "__main__":
    main()
