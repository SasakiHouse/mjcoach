"""公開用のリポジトリに上げる中身を作り、個人の情報が入っていないかを調べる（スマホ版を GitHub Pages で配るため）。

使い方（プロジェクトのフォルダで）:
  python scripts\\publish_pages.py export          上げる中身を作り直して調べる。外には何も出さない
  python scripts\\publish_pages.py push "ひとこと"  export の後、GitHub に上げる（外向きの操作。持ち主の了承を得てから）

作る物（どちらも _cache\\public の中。それぞれが git のリポジトリで、上げ先は REPO_URL）:
  src\\   ソース（main ブランチ）
          = git が知っているファイル（追跡している物＋ .gitignore に当たらない新しい物）から SKIP を外し、
            scripts\\public\\README.md を README.md として、vendor\\Mortal\\LICENSE（AGPL-3.0 の全文）を LICENSE として足した物
  site\\  配るページ（gh-pages ブランチ。GitHub Pages がそのまま配る）
          = dist\\mobile\\sw.js と、その中の一覧（FILES）にあるファイルだけ。後から置いた物（音の聴き比べのページなど）は入れない
          ＋ .nojekyll（GitHub Pages に「そのまま配って」と伝える空のファイル）
          gh-pages に別に置いてあるフォルダ（KEEP_SITE。測量士 合格トレーナーの sokuryo\\）は消さずに残す

調べる事（1 つでも当たれば止まる。zip の中も、プログラムの中身（wasm など）も見る）:
  ・config\\publish_words.txt の言葉（この PC のユーザー名・人の名前など。1 行に 1 つ。このファイルは git に入れない）
  ・メールアドレス（gmail）・家の中のアドレス（192.168.…）・C:\\Users\\名前 の形のパス・鍵やトークンらしい物
  見つけた物が「元から公開されている物の一部」で問題ない時は、下の ALLOW に理由つきで足す。

直す入口: 上げ先 = REPO_URL、外すファイル = SKIP、見逃してよい物 = ALLOW。
"""
from __future__ import annotations

import gzip
import io
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

PROJ = Path(__file__).resolve().parents[1]
DIST = PROJ / "dist" / "mobile"
PUBLIC = PROJ / "_cache" / "public"
SRC, SITE = PUBLIC / "src", PUBLIC / "site"
REPO_URL = "https://github.com/SasakiHouse/mjcoach.git"
PAGE_URL = "https://sasakihouse.github.io/mjcoach/"
WORDS_FILE = PROJ / "config" / "publish_words.txt"
# gh-pages に麻雀コーチとは別に置いてあるフォルダ。ページを置き直す時も消さない（測量士 合格トレーナー = https://sasakihouse.github.io/mjcoach/sokuryo/）
KEEP_SITE = frozenset({"sokuryo"})

# ソースに入れないファイル: 作業の覚え書き（個人の名前・この PC のパスが入っている）と、非公開のリポジトリ用の README
SKIP = {"CLAUDE.md", "README.md"}

# どこにあっても当たれば止める形（言葉の一覧とは別。ここに書いてあるのは形だけなので、公開してよい）
PATTERNS = {
    "メールアドレス（gmail）": re.compile(rb"[A-Za-z0-9._%+-]+@gmail\.com"),
    "家の中のアドレス": re.compile(rb"192\.168\.\d{1,3}\.\d{1,3}"),
    "C:\\Users\\名前 の形のパス": re.compile(rb"[A-Za-z]:\\+Users\\+[A-Za-z0-9_.-]+"),
    "GitHub のトークン": re.compile(rb"gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}"),
    "Hugging Face のトークン": re.compile(rb"hf_[A-Za-z0-9]{30,}"),
    "Anthropic の鍵": re.compile(rb"sk-ant-[A-Za-z0-9_-]{20,}"),
    "秘密鍵": re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
}
# 見逃してよい物: (ファイルの名前の正規表現, 当たった文字列の正規表現, 理由)
ALLOW = [
    (r"(^|/)tiles/[A-Za-z0-9-]+\.svg$", rb"C:\\+Users\\+Fluffy",
     "牌の絵（FluffyStuff/riichi-mahjong-tiles、CC0）に元から入っている、作者の書き出し先の名前"),
    (r"^pyodide/", rb"[A-Za-z0-9._%+-]+@gmail\.com",
     "Pyodide（npm の物をそのまま）の中の Python の標準ライブラリに元から書いてある、作者の連絡先"),
    (r"^pyodide/", rb"192\.168\.\d{1,3}\.\d{1,3}",
     "同じく、標準ライブラリの説明文の中の例のアドレス"),
]


def run(cmd: list[str], cwd: Path, check: bool = True) -> str:
    r = subprocess.run(cmd, cwd=cwd, capture_output=True)
    out = (r.stdout + r.stderr).decode("utf-8", "replace").strip()
    if check and r.returncode != 0:
        sys.exit(f"失敗: {' '.join(cmd)}\n{out}")
    return out


def source_files() -> list[str]:
    out = subprocess.run(["git", "-c", "core.quotepath=false", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                         cwd=PROJ, capture_output=True, check=True).stdout.decode("utf-8")
    names = sorted({n for n in out.split("\0") if n and n not in SKIP and (PROJ / n).is_file()})
    return names


def site_files() -> tuple[str, list[str]]:
    sw = DIST / "sw.js"
    if not sw.exists():
        sys.exit("dist\\mobile\\sw.js がありません。先に python scripts\\build_mobile.py")
    text = sw.read_text(encoding="utf-8")
    version = text.split('const VERSION = "', 1)[1].split('"', 1)[0]
    body = text.split("const FILES = ", 1)[1]
    files = json.loads(body[: body.index("};") + 1])
    return version, sorted(files) + ["sw.js"]


def clear(tree: Path, keep: frozenset[str] = frozenset()) -> None:
    """.git と keep の名前以外を全部消す（無くなったファイルが残らないように、毎回まっさらから置き直す）。"""
    tree.mkdir(parents=True, exist_ok=True)
    for p in tree.iterdir():
        if p.name == ".git" or p.name in keep:
            continue
        if p.is_dir():
            shutil.rmtree(p)
        else:
            p.unlink()


def put(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)


def words() -> list[str]:
    if not WORDS_FILE.exists():
        sys.exit(f"{WORDS_FILE} がありません。公開してはいけない言葉（この PC のユーザー名・人の名前など）を 1 行に 1 つ書いて置いてください")
    ws = [w.strip() for w in WORDS_FILE.read_text(encoding="utf-8-sig").splitlines()]
    ws = [w for w in ws if w and not w.startswith("#")]
    if not ws:
        sys.exit(f"{WORDS_FILE} が空です")
    return ws


def scan_bytes(name: str, data: bytes, ws: list[str], hits: list[str]) -> None:
    if name.lower().endswith(".gz"):   # 圧縮してある物は、開いた中身を見る
        try:
            data = gzip.decompress(data)
        except (OSError, EOFError):
            pass
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = None
    if text is not None:
        low_t = text.lower()
        for i, w in enumerate(ws):
            if w.lower() in low_t:
                hits.append(f"{name}: 言葉の一覧の {i + 1} 行目")
    else:
        # 文字として読めない中身（wasm・モデルなど）は、バイトの並びで探す。短い並び（5 バイト未満。漢字 1 文字など）は
        # 圧縮したデータやモデルの数字の中にたまたま現れるので、探さない（その言葉は 2 文字以上の形でも一覧に書いておく）
        low_b = data.lower()
        for i, w in enumerate(ws):
            for enc in ("utf-8", "utf-16-le"):
                key = w.lower().encode(enc)
                if len(key) >= 5 and key in low_b:
                    hits.append(f"{name}: 言葉の一覧の {i + 1} 行目（{enc} のバイト）")
                    break
    for label, pat in PATTERNS.items():
        for m in pat.finditer(data):
            found = m.group(0)
            if any(re.search(fp, name) and re.fullmatch(mp, found) for fp, mp, _ in ALLOW):
                continue
            hits.append(f"{name}: {label} … {found[:60].decode('latin-1')}")
            break


def scan_tree(tree: Path, ws: list[str]) -> tuple[int, list[str]]:
    hits: list[str] = []
    n = 0
    for p in sorted(tree.rglob("*")):
        if not p.is_file() or ".git" in p.relative_to(tree).parts:
            continue
        name = p.relative_to(tree).as_posix()
        if p.stat().st_size > 95 * 1024 * 1024:
            hits.append(f"{name}: 95MB を超えている（GitHub は 100MB までしか受け取らない）")
        data = p.read_bytes()
        n += 1
        scan_bytes(name, data, ws, hits)
        for w in ws:   # ファイルの名前そのもの
            if w.lower() in name.lower():
                hits.append(f"{name}: 名前に言葉の一覧の言葉")
        if p.suffix.lower() in (".zip", ".whl"):
            try:
                with zipfile.ZipFile(io.BytesIO(data)) as z:
                    for info in z.infolist():
                        if not info.is_dir():
                            n += 1
                            scan_bytes(f"{name}!{info.filename}", z.read(info), ws, hits)
            except zipfile.BadZipFile:
                hits.append(f"{name}: zip として開けない")
    return n, hits


def export() -> str:
    ws = words()
    # ---- ソース
    names = source_files()
    clear(SRC)
    for n in names:
        put(PROJ / n, SRC / n)
    put(PROJ / "scripts" / "public" / "README.md", SRC / "README.md")
    put(PROJ / "vendor" / "Mortal" / "LICENSE", SRC / "LICENSE")
    # ---- ページ
    version, files = site_files()
    clear(SITE, KEEP_SITE)
    for n in files:
        put(DIST / n, SITE / n)
    (SITE / ".nojekyll").write_bytes(b"")
    (SITE / ".gitattributes").write_bytes(b"* -text\n")   # 改行を変えない（中身を 1 バイトも変えずに上げる）
    # ---- 調べる
    bad: list[str] = []
    for label, tree in (("ソース", SRC), ("ページ", SITE)):
        n, hits = scan_tree(tree, ws)
        size = sum(p.stat().st_size for p in tree.rglob("*") if p.is_file() and ".git" not in p.relative_to(tree).parts)
        print(f"{label}: {tree}  調べたファイル {n} 個（zip の中も数える）、{size / 1048576:.1f} MB、当たり {len(hits)} 件", flush=True)
        bad += [f"[{label}] {h}" for h in hits]
    print(f"ページの版: {version}（しまうファイル {len(files) - 1} 個＋ sw.js）", flush=True)
    if bad:
        print("公開してはいけない物が見つかりました。上げません:")
        for h in bad[:60]:
            print("  " + h)
        sys.exit(1)
    print("EXPORT OK（個人の情報・鍵は見つからなかった）")
    return version


def ensure_repo(tree: Path, branch: str) -> None:
    if not (tree / ".git").exists():
        run(["git", "init", "-b", branch], tree)
        run(["git", "remote", "add", "origin", REPO_URL], tree)
    run(["git", "config", "core.autocrlf", "false"], tree)
    email = run(["git", "config", "user.email"], tree, check=False)
    if not email.endswith("@users.noreply.github.com"):
        sys.exit("git の user.email が GitHub の noreply のアドレスではありません（個人のメールアドレスを公開しないため、止めます）")


def follow_site(branch: str) -> None:
    """ページ（gh-pages）を GitHub の最新の上に重ねる。KEEP_SITE のフォルダは GitHub にある物をそのまま残す。
    （別のところから gh-pages に足された物があっても、押し返されず、消しもしないように）"""
    run(["git", "fetch", "origin", branch], SITE, check=False)
    if subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"origin/{branch}"], cwd=SITE, capture_output=True).returncode:
        return   # まだ GitHub に無い（初めて上げる時）
    run(["git", "reset", "--soft", f"origin/{branch}"], SITE)
    have = run(["git", "ls-tree", "--name-only", f"origin/{branch}"], SITE).splitlines()
    for name in sorted(KEEP_SITE):
        if name in have:
            run(["git", "checkout", f"origin/{branch}", "--", name], SITE)


def push(message: str) -> None:
    version = export()
    for label, tree, branch in (("ソース", SRC, "main"), ("ページ", SITE, "gh-pages")):
        ensure_repo(tree, branch)
        if tree == SITE:
            follow_site(branch)
        run(["git", "add", "-A"], tree)
        if run(["git", "status", "--porcelain"], tree):
            msg = f"{message}\n\nページの版: {version}\n\nCo-Authored-By: Claude Fable 5.2 <noreply@anthropic.com>\n"
            f = PUBLIC / "commit_message.txt"
            f.write_text(msg, encoding="utf-8", newline="\n")
            run(["git", "commit", "-F", str(f)], tree)
            print(f"{label}: コミット {run(['git', 'log', '-1', '--format=%h %s'], tree)}", flush=True)
        else:
            print(f"{label}: 変わった所なし", flush=True)
        print(run(["git", "push", "-u", "origin", branch], tree).splitlines()[-1], flush=True)
    print(f"PUSH OK。ページ: {PAGE_URL}（反映まで 1〜2 分）")


def main() -> None:
    if len(sys.argv) >= 2 and sys.argv[1] == "export":
        export()
    elif len(sys.argv) >= 3 and sys.argv[1] == "push":
        push(sys.argv[2])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
