"""スマホ単体版（dist\\mobile）を、家の Wi-Fi の中だけで、スマホが信頼する https で配る（公開せずにスマホへ入れる道）。

なぜ要るか: オフラインで使う仕組み（サービスワーカー）は、スマホが「信頼できる https」と認めた場所でしか働かない。
           自分で作った証明書のままだと警告を押して開けても、オフラインの保存はできない。
           そこで、この PC 専用の「証明書を出す元（CA）」を作り、スマホにそれを 1 回だけ信頼させる。
           この CA は「この PC の家の中のアドレス 1 つ」にしか証明書を出せない形（名前の制限つき）で作るので、
           鍵が漏れても、ほかのサイトになりすます事には使えない（selftest が、ほかの名前・ほかのアドレスの
           証明書を実際に作って、はねられる事を確かめる）。
           制限は 2 つ要る: IP はこのアドレスだけ／DNS の名前は使えない名前（mahjong-coach.invalid）だけ。
           IP の制限だけだと、DNS の名前の証明書は制限なしで出せてしまう（名前の種類ごとの制限なので）。
           そのうえで、CA の鍵（ca.key）はサーバーの証明書を出した直後に消す（残さなければ漏れない）。

使い方（プロジェクトのフォルダで。PowerShell なら先に . .\\scripts\\env.ps1）:
  python scripts\\mobile_lan.py cert       証明書を作る（config\\lan-cert\\。もうあれば、アドレスが同じなら作り直さない）
  python scripts\\mobile_lan.py selftest   この PC の中だけ（127.0.0.1）で https を起こして、証明書と配り方を確かめる
  python scripts\\mobile_lan.py serve      家の Wi-Fi の中に配る（Ctrl+C で止める）。**外向きの操作なので、利用者の了承を得てから**
      https://<この PC のアドレス>:8781/   アプリ本体（dist\\mobile）
      http://<この PC のアドレス>:8782/    スマホに CA を入れるための案内と証明書（http。ここには秘密は置かない）
  オプション: --ip 192.168.x.x（自動で分からない時）

スマホ側の手順は、http の案内のページ（このファイルの GUIDE）に書いてある。

置き場所: config\\lan-cert\\ は git に入れない（.gitignore）。server.key がサーバーの鍵（人に渡さない）。
          CA の鍵は残していないので、証明書を作り直す時（アドレスが変わった・820 日たった）は CA ごと新しくなり、
          スマホに入れ直しになる。フォルダを消した時も同じ。
この PC のアドレスが変わると（ルーターが配り直した時）、スマホに入れたアプリはそのまま動くが、新しい版は入らない。
その時は cert をやり直す（CA は同じアドレスにしか出せないので、CA ごと作り直してスマホに入れ直す）。
"""
from __future__ import annotations

import argparse
import functools
import http.server
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

PROJ = Path(__file__).resolve().parents[1]
DIST = PROJ / "dist" / "mobile"
CERT = PROJ / "config" / "lan-cert"
HTTPS_PORT = 8781
HTTP_PORT = 8782
CA_FILE = "mahjong-coach-ca.cer"
CERT_FORMAT = 3   # 証明書の作りを変えたら上げる（古い作りの物は cert が作り直す）
DNS_LOCK = "mahjong-coach.invalid"   # .invalid は「存在しない」と決まっている名前。DNS の名前をここだけに縛る

GUIDE = """<!doctype html><html lang="ja"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>麻雀コーチをスマホに入れる</title>
<style>body{{font-family:-apple-system,"Hiragino Sans","Yu Gothic UI",sans-serif;margin:0;padding:18px;line-height:1.7;background:#10161f;color:#eef3fa}}
h1{{font-size:20px}}h2{{font-size:17px;color:#ffd25a;margin-top:26px}}a.btn{{display:inline-block;background:#f26a00;color:#fff;
padding:12px 22px;border-radius:999px;text-decoration:none;font-weight:700;margin:8px 0}}code{{background:#1e2733;padding:2px 6px;border-radius:6px}}
li{{margin:6px 0}}.muted{{color:#93a1b5;font-size:14px}}</style>
<h1>麻雀コーチをスマホに入れる</h1>
<p class="muted">家の Wi-Fi につないだスマホで、この順に進めてください。1 と 2 は最初の 1 回だけです。</p>
<h2>1. 証明書を入れる</h2>
<p><a class="btn" href="/{ca}">証明書をダウンロード</a></p>
<ul>
<li><b>iPhone</b>: 「許可」を押す → 「設定」を開く →（いちばん上の）「ダウンロード済みのプロファイル」→「インストール」。</li>
<li><b>Android</b>: 「設定」→「セキュリティ」→「暗号化と認証情報」→「証明書のインストール」→「CA 証明書」で、ダウンロードしたファイルを選ぶ。</li>
</ul>
<h2>2. 証明書を信頼する（iPhone だけ）</h2>
<ul><li>「設定」→「一般」→「情報」→ いちばん下の「証明書信頼設定」→「Mahjong Coach Local CA」をオンにする。</li></ul>
<h2>3. アプリを開いて、ホーム画面に置く</h2>
<p><a class="btn" href="https://{ip}:{port}/">麻雀コーチを開く</a></p>
<ul>
<li><b>iPhone（Safari）</b>: 下の「共有」ボタン →「ホーム画面に追加」。</li>
<li><b>Android（Chrome）</b>: 右上のメニュー →「アプリをインストール」または「ホーム画面に追加」。</li>
</ul>
<h2>4. ホーム画面のアイコンから 1 回開く（家の Wi-Fi のまま）</h2>
<ul>
<li>スマホを横に持つ。画面の向きのロックを掛けたままでも、横向きの画面で出ます（その時は、スマホの上の端を左にして持つ）。</li>
<li>左上に「オフラインで使えます」と出るまで待つ（最初は約 70MB を読み込みます。家の Wi-Fi なら 1 分ほど）。</li>
<li>これで、次からは電波が無くても、PC が動いていなくても打てます。</li>
<li class="muted">iPhone は、Safari で開いた時とホーム画面のアイコンで保存場所が別です。必ずアイコンの方で 1 回待ってください。</li>
</ul>
<h2>新しい版を入れる時</h2>
<ul><li>PC で配っている間に、家の Wi-Fi でアプリを開く →「新しい版があります」と出たら、アプリを閉じて開き直す。</li></ul>
<p class="muted">この証明書は、この PC の家の中のアドレス（{ip}）にしか使えない形で作ってあり、作るのに使った鍵は消してあります。
やめる時は、iPhone は「設定」→「一般」→「VPN とデバイス管理」から、Android は「ユーザー認証情報」から消せます。</p>
</html>"""


def log(msg: str) -> None:
    print(msg, flush=True)


def lan_ip() -> str:
    """この PC の、家の中のアドレス（外へ出る時に使う口のアドレス。何も送らない）。"""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("192.0.2.1", 9))
        return s.getsockname()[0]


def openssl() -> str:
    cands = [os.environ.get("MJ_OPENSSL"), shutil.which("openssl"), r"C:\Program Files\Git\usr\bin\openssl.exe",
             r"C:\Program Files\Git\mingw64\bin\openssl.exe"]
    for c in cands:
        if c and Path(c).exists():
            return c
    raise SystemExit("openssl が見つかりません（Git for Windows に入っている物を使います。場所は環境変数 MJ_OPENSSL でも指定できます）")


def run(args: list[str]) -> str:
    r = subprocess.run(args, cwd=str(CERT), capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise SystemExit(f"失敗: {' '.join(args[:3])} ...\n{r.stdout}\n{r.stderr}")
    return r.stdout + r.stderr


def make_cert(ip: str, force: bool = False) -> dict:
    CERT.mkdir(parents=True, exist_ok=True)
    info_p = CERT / "info.json"
    if info_p.exists() and not force:
        info = json.loads(info_p.read_text(encoding="utf-8"))
        files_ok = all((CERT / n).exists() for n in ("ca.crt", "server.crt", "server.key", CA_FILE)) and not (CERT / "ca.key").exists()
        if info.get("ip") == ip and info.get("format") == CERT_FORMAT and files_ok:
            log(f"証明書はもうあります（{ip} 用、{info.get('created')}）。作り直しません")
            return info
        if info.get("ip") != ip:
            log(f"アドレスが変わったので作り直します（前 {info.get('ip')} → 今 {ip}）。スマホには新しい証明書を入れ直してください")
        else:
            log("証明書の作りが古いので作り直します。スマホに前の証明書を入れていたら、入れ直してください")
    ossl = openssl()
    (CERT / "ca.cnf").write_text(f"""[req]
distinguished_name = dn
prompt = no
x509_extensions = v3_ca
[dn]
CN = Mahjong Coach Local CA ({ip})
O = mahjong-coach (this PC only)
[v3_ca]
basicConstraints = critical, CA:TRUE, pathlen:0
keyUsage = critical, keyCertSign, cRLSign
subjectKeyIdentifier = hash
nameConstraints = critical, permitted;IP:{ip}/255.255.255.255, permitted;DNS:{DNS_LOCK}
""", encoding="ascii", newline="\n")
    (CERT / "srv.cnf").write_text(f"""[req]
distinguished_name = dn
prompt = no
[dn]
CN = lan.{DNS_LOCK}
O = mahjong-coach
[v3_srv]
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature, keyEncipherment
extendedKeyUsage = serverAuth
subjectAltName = IP:{ip}
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid
""", encoding="ascii", newline="\n")
    # サーバーの証明書の名前（CN）は、許した DNS の名前の中の物にする。CN にアドレスを書くと、確かめる側によっては
    # CN を DNS の名前として制限に照らし、はねる（openssl verify がそうだった）。つなぐ先の照合は SAN（IP）でする
    run([ossl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key", "-out", "ca.crt", "-days", "3650",
         "-sha256", "-config", "ca.cnf"])
    run([ossl, "req", "-new", "-newkey", "rsa:2048", "-nodes", "-keyout", "server.key", "-out", "server.csr", "-config", "srv.cnf"])
    # サーバーの証明書は 820 日（スマホは、自分で入れた CA の証明書でも 825 日より長い物を受け付けない）
    run([ossl, "x509", "-req", "-in", "server.csr", "-CA", "ca.crt", "-CAkey", "ca.key", "-CAcreateserial", "-out", "server.crt",
         "-days", "820", "-sha256", "-extfile", "srv.cnf", "-extensions", "v3_srv"])
    run([ossl, "x509", "-in", "ca.crt", "-outform", "der", "-out", CA_FILE])
    out = run([ossl, "verify", "-CAfile", "ca.crt", "server.crt"])
    if "OK" not in out:
        raise SystemExit(f"作った証明書を確かめられません: {out}")
    # 鍵が漏れた時のまね: この CA で、ほかの名前・ほかのアドレスの証明書を作ってみる。確かめる側にはねられること
    other_ip = ".".join(ip.split(".")[:3] + [str((int(ip.split(".")[3]) % 250) + 1)])
    problems: list[str] = []
    for label, san in (("ほかのサイトの名前", "DNS:example.com"), ("ほかのアドレス", f"IP:{other_ip}")):
        problems += forged_rejected(label, san)
    # CA の鍵は、ここで消す（この後は誰もこの CA で証明書を出せない）
    for n in ("ca.key", "server.csr", "ca.srl"):
        (CERT / n).unlink(missing_ok=True)
    if problems:
        raise SystemExit("名前の制限が効いていません: " + " / ".join(problems))
    info = {"ip": ip, "created": time.strftime("%Y-%m-%d %H:%M"), "server_days": 820, "ca_days": 3650, "format": CERT_FORMAT,
            "forged_rejected": True, "ca_key": "deleted"}
    info_p.write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"証明書を作りました: {CERT}（{ip} 用。CA は 10 年、サーバーの証明書は 820 日。CA の鍵は消しました）")
    return info


class AppHandler(http.server.SimpleHTTPRequestHandler):
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map,
                      ".wasm": "application/wasm", ".js": "text/javascript", ".mjs": "text/javascript",
                      ".webmanifest": "application/manifest+json", ".onnx": "application/octet-stream",
                      ".svg": "image/svg+xml", ".json": "application/json", ".txt": "text/plain; charset=utf-8",
                      ".md": "text/plain; charset=utf-8"}

    def end_headers(self) -> None:
        # いつも「変わっていないか」を聞き直させる（新しい版を置いた時に古い物が残らないように。変わっていなければ中身は送らない）
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def log_message(self, fmt, *args):  # noqa: ANN001
        log(f"  {self.client_address[0]} {fmt % args}")


def guide_handler(ip: str):
    page = GUIDE.format(ca=CA_FILE, ip=ip, port=HTTPS_PORT).encode("utf-8")
    ca = (CERT / CA_FILE).read_bytes()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?")[0]
            if path == "/" + CA_FILE:
                body, ctype = ca, "application/x-x509-ca-cert"
            elif path in ("/", "/index.html"):
                body, ctype = page, "text/html; charset=utf-8"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):  # noqa: ANN001
            log(f"  {self.client_address[0]} {fmt % args}")
    return Handler


def https_server(host: str, port: int) -> http.server.ThreadingHTTPServer:
    httpd = http.server.ThreadingHTTPServer((host, port), functools.partial(AppHandler, directory=str(DIST)))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(str(CERT / "server.crt"), str(CERT / "server.key"))
    httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
    return httpd


def need_dist() -> None:
    if not (DIST / "sw.js").exists():
        raise SystemExit("dist\\mobile がありません。先に python scripts\\build_mobile.py")


def selftest(ip: str) -> int:
    """127.0.0.1 だけで https を起こして、証明書のつながり（CA → サーバー）と、配るファイルの種類を確かめる。"""
    need_dist()
    make_cert(ip)
    port = 8799
    httpd = https_server("127.0.0.1", port)
    th = threading.Thread(target=httpd.serve_forever, daemon=True)
    th.start()
    problems: list[str] = []
    try:
        ctx = ssl.create_default_context(cafile=str(CERT / "ca.crt"))
        ctx.check_hostname = False   # 証明書の名前は家の中のアドレス。ここでは 127.0.0.1 でつなぐので名前は見ない（つながりは確かめる）
        want = {"index.html": "text/html", "sw.js": "javascript", "manifest.webmanifest": "application/manifest+json",
                "mjcore.wasm": "application/wasm", "mjworker.js": "javascript", "icon-180.png": "image/png"}
        for name, ctype in want.items():
            with urllib.request.urlopen(f"https://127.0.0.1:{port}/{name}", context=ctx, timeout=20) as r:
                got = r.headers.get("Content-Type", "")
                n = len(r.read())
                log(f"  {name}: {r.status} {got} {n:,} バイト")
                if ctype not in got or n == 0:
                    problems.append(f"{name}: 種類が違う／空（{got}、{n}）")
        # CA を渡さなければ、つながらないこと（証明書がほかの元から信頼されていない = この CA だけが頼り）
        try:
            urllib.request.urlopen(f"https://127.0.0.1:{port}/index.html", context=ssl.create_default_context(), timeout=10)
            problems.append("CA なしでもつながった（おかしい）")
        except (ssl.SSLError, urllib.error.URLError):
            log("  CA を渡さないとつながらない: そのとおり")
    finally:
        httpd.shutdown()
        httpd.server_close()
    text = run([openssl(), "x509", "-in", "ca.crt", "-noout", "-text"])
    if "Name Constraints: critical" not in text or f"IP:{ip}/255.255.255.255" not in text or f"DNS:{DNS_LOCK}" not in text:
        problems.append("CA に名前の制限が付いていない")
    else:
        log(f"  CA の名前の制限: IP は {ip} だけ・DNS は {DNS_LOCK} だけ（そのとおり）")
    info = json.loads((CERT / "info.json").read_text(encoding="utf-8"))
    if (CERT / "ca.key").exists():
        problems.append("CA の鍵（ca.key）が残っている")
    elif not info.get("forged_rejected"):
        problems.append("作った時の「ほかの名前の証明書がはねられるか」の確認の記録が無い")
    else:
        log("  CA の鍵は残っていない・作った時に、ほかの名前とほかのアドレスの証明書がはねられる事を確かめてある（そのとおり）")
    sub = run([openssl(), "x509", "-in", "server.crt", "-noout", "-ext", "subjectAltName,extendedKeyUsage"])
    if f"IP Address:{ip}" not in sub or "TLS Web Server Authentication" not in sub:
        problems.append(f"サーバーの証明書の中身が違う: {sub}")
    if problems:
        log("だめだった所:")
        for p in problems:
            log("   " + p)
        return 1
    log("LAN SELFTEST PASSED")
    return 0


def forged_rejected(label: str, san: str) -> list[str]:
    """この CA の鍵で san の証明書を作り、openssl verify がはねるかを見る。作った物はすぐ消す。"""
    ossl = openssl()
    names = ["forged.cnf", "forged.key", "forged.csr", "forged.crt", "ca.srl"]
    try:
        (CERT / "forged.cnf").write_text(f"""[req]
distinguished_name = dn
prompt = no
[dn]
CN = forged test
[v3_srv]
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature, keyEncipherment
extendedKeyUsage = serverAuth
subjectAltName = {san}
""", encoding="ascii", newline="\n")
        run([ossl, "req", "-new", "-newkey", "rsa:2048", "-nodes", "-keyout", "forged.key", "-out", "forged.csr", "-config", "forged.cnf"])
        run([ossl, "x509", "-req", "-in", "forged.csr", "-CA", "ca.crt", "-CAkey", "ca.key", "-CAcreateserial", "-out", "forged.crt",
             "-days", "2", "-sha256", "-extfile", "forged.cnf", "-extensions", "v3_srv"])
        r = subprocess.run([ossl, "verify", "-CAfile", "ca.crt", "forged.crt"], cwd=str(CERT), capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        out = (r.stdout + r.stderr).strip().replace("\n", " / ")
        if r.returncode == 0:
            return [f"{label}（{san}）の証明書が通ってしまった: {out}"]
        if "permitted subtree violation" not in out and "excluded subtree violation" not in out:
            return [f"{label}（{san}）ははねられたが、理由が名前の制限ではない: {out}"]
        log(f"  {label}（{san}）の証明書は、はねられる: そのとおり")
        return []
    finally:
        for n in names:
            (CERT / n).unlink(missing_ok=True)


def serve(ip: str) -> int:
    need_dist()
    make_cert(ip)
    app = https_server(ip, HTTPS_PORT)
    guide = http.server.ThreadingHTTPServer((ip, HTTP_PORT), guide_handler(ip))
    threading.Thread(target=guide.serve_forever, daemon=True).start()
    log("家の Wi-Fi の中に配っています（止めるには Ctrl+C）")
    log(f"  スマホで最初に開く案内:  http://{ip}:{HTTP_PORT}/")
    log(f"  アプリ本体:              https://{ip}:{HTTPS_PORT}/")
    try:
        app.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        guide.shutdown()
        guide.server_close()
        app.server_close()
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["cert", "selftest", "serve"])
    ap.add_argument("--ip", default=None)
    ap.add_argument("--force", action="store_true", help="cert: アドレスが同じでも作り直す")
    a = ap.parse_args()
    ip = a.ip or lan_ip()
    if a.cmd == "cert":
        make_cert(ip, a.force)
        return 0
    if a.cmd == "selftest":
        return selftest(ip)
    return serve(ip)


if __name__ == "__main__":
    sys.exit(main())
