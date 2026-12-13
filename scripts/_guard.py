"""確認用のスクリプトが、利用者の設定と牌譜を持つサーバーを相手にしないための検査。

ui_check・ui_auto_check・ws_autoplay などは、設定を書き換え、対局を牌譜に残す。
ふだんのサーバー（麻雀コーチ.exe で起こしたもの）を相手にすると、利用者の設定が変わり、
牌譜の一覧にテストの対局が混ざる。なので、確認用のサーバー（scripts\\test_server.ps1 で起こす。
設定と牌譜は _cache\\test-data）を相手にしている時だけ動くようにする。

配布の一式を別の場所に展開して確かめる時（scripts\\dist_check.ps1）だけは、環境変数
MJCOACH_ALLOW_USER_DATA=1 で通す（相手は展開した写しで、利用者のものではないため）。
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request


def require_test_server() -> None:
    port = os.environ.get("MJCOACH_PORT") or 8765
    if os.environ.get("MJCOACH_ALLOW_USER_DATA") == "1":
        return
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=5) as r:
            status = json.loads(r.read().decode("utf-8"))
    except Exception as ex:
        sys.exit(f"ポート {port} のサーバーが応答しません（{type(ex).__name__}）。"
                 "先に確認用のサーバーを起こす: powershell -File scripts\\test_server.ps1")
    if status.get("data") != "test":
        sys.exit(f"ポート {port} のサーバーは利用者の設定と牌譜を使っています。このスクリプトは設定を書き換え、"
                 "対局を牌譜に残すので、ここでは動かしません。確認用のサーバーを起こして、同じ窓で "
                 "$env:MJCOACH_PORT = '8771' を入れてから動かす: powershell -File scripts\\test_server.ps1")
