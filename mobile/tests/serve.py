"""突き合わせのページ（mobile/tests/check.html）を配る小さなサーバー。読むだけ（GET だけ）。

使い方:  python mobile/tests/serve.py [port=8783]
  - プロジェクトのフォルダの根から配る。ただし下の ALLOW にある所だけ（設定や対局の記録は配らない）
  - 127.0.0.1 だけで待つ（ブラウザは 127.0.0.1 を安全な接続として扱うので、HTTP のままでスレッドも使える）
  - スレッド（SharedArrayBuffer）に要るヘッダー COOP / COEP を付ける
"""
from __future__ import annotations

import functools
import http.server
import sys
from pathlib import Path

PROJ = Path(__file__).resolve().parents[2]
ALLOW = (
    "/mobile/",
    "/logs/selfplay/",
    "/_cache/mjcore-check/expected/",
    "/_cache/mjcore-check/pyapp.zip",
    "/_cache/mobile-spike/web/package/dist/",
    "/_cache/mobile-spike/web/pyodide/",
    "/_cache/mobile-spike/web/mortal.onnx",
)


class Handler(http.server.SimpleHTTPRequestHandler):
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map,
                      ".wasm": "application/wasm", ".mjs": "text/javascript", ".js": "text/javascript",
                      ".onnx": "application/octet-stream", ".zip": "application/zip", ".json": "application/json"}

    def _allowed(self) -> bool:
        p = self.path.split("?")[0]
        return ".." not in p and any(p.startswith(a) for a in ALLOW)

    def do_GET(self) -> None:
        if not self._allowed():
            self.send_error(404)
            return
        super().do_GET()

    def do_HEAD(self) -> None:
        if not self._allowed():
            self.send_error(404)
            return
        super().do_HEAD()

    def list_directory(self, path):  # フォルダの中身は見せない
        self.send_error(404)
        return None

    def end_headers(self) -> None:
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Embedder-Policy", "require-corp")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, *args) -> None:  # 静かに
        pass


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8783
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), functools.partial(Handler, directory=str(PROJ)))
    print(f"serving {PROJ} (allow-list only) at http://127.0.0.1:{port}/", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
