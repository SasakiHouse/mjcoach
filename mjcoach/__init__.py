"""mahjong-coach: 麻雀 AI「Miai」と打って、その場で指摘される麻雀の練習ツール。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

PROJ = Path(__file__).resolve().parents[1]
# ルール（合法手・シャンテン数など）は Mortal の libriichi を使う。libriichi.pyd は vendor\Mortal\mortal に置く
MORTAL_PY_DIR = PROJ / "vendor" / "Mortal" / "mortal"
# 打ち手とコーチは Miai。推論エンジン Mikiri（mikiri_c.dll と mikiri.json）とモデル（README の表）
MIKIRI_DIR = PROJ / "vendor" / "mikiri"
MIAI_MODEL = PROJ / "models" / "miai-2612" / "riichi-4p-2612.safetensors"

# 設定と牌譜の置き場所。ふだんは config\settings.json と logs\games（利用者のもの）。
# 確認用のサーバーは、環境変数 MJCOACH_DATA でほかのフォルダに向ける（scripts\test_server.ps1）。
# テストが利用者の設定を書き換えたり、牌譜の一覧にテストの対局を混ぜたりしないため。
_DATA = os.environ.get("MJCOACH_DATA")
TEST_DATA = bool(_DATA)
SETTINGS_PATH = (Path(_DATA) / "settings.json") if _DATA else PROJ / "config" / "settings.json"
GAMES_DIR = (Path(_DATA) / "games") if _DATA else PROJ / "logs" / "games"

# libriichi.pyd は Mortal の mortal フォルダに置いてある（公式の手順どおり）
if str(MORTAL_PY_DIR) not in sys.path:
    sys.path.insert(0, str(MORTAL_PY_DIR))
