# 麻雀コーチ

麻雀 AI「Miai」3 体と四人麻雀（半荘）を打ち、自分の打牌・鳴き・リーチが Miai の判断と大きくズレた時に、
その場で「推奨の手」と「理由」を教えてくれる練習ツールです。

**スマホで開く: https://sasakihouse.github.io/mjcoach/**

- スマホのブラウザの中だけで動きます。AI もスマホの中で動くので、打った内容はどこにも送られません。
- 最初に開いた時に約 70MB を読み込みます（Wi‑Fi で開くのがおすすめ）。2 回目からは電波が無くても開けます。
- 横向きの画面で使います（縦に持っても、横向きの画面で出ます）。
- ルールは天鳳の段位戦に合わせています（四人麻雀・東南戦・喰いタンあり・赤あり）。
- 無料・無保証です。
- AI は nanomena さんの Miai Mahjong（https://riichi.miai.moe/ ）です。作者は、人と打つオンライン対局の最中の手助けに Miai を使わないよう求めています。このツールは AI 相手の練習用です。

## スマホに入れる（ホーム画面に置く）

iPhone（Safari）:

1. Safari で上の URL を開く
2. 下の共有ボタン（四角から矢印が出ている絵）→「ホーム画面に追加」
3. ホーム画面にできた「麻雀コーチ」のアイコンから開く

Android（Chrome）:

1. Chrome で上の URL を開く
2. 右上のメニュー →「アプリをインストール」または「ホーム画面に追加」
3. ホーム画面にできたアイコンから開く

新しい版が出た時は、アプリを開くと左上に「新しい版があります」と出ます。アプリを閉じて開き直すと入ります。

確かめた機種は iPhone 17 の Safari だけです。Android と古い iPhone では確かめていません。
設定と牌譜はスマホの中（ブラウザの保存場所）に置かれます。ブラウザのデータを消すと一緒に消えます。

## このリポジトリの中身

AGPL-3.0 のため、スマホ版のページを作っているソースを全部ここに置いています。

| フォルダ | 中身 |
|---|---|
| `mjcoach\` | 卓（牌山・ツモ・鳴き・和了・点数・進行）、コーチ（悪手の判定）、理由の文（Python） |
| `web\` | 画面（HTML・CSS・JavaScript）。牌の絵は `web\tiles\` |
| `mobile\web\` | スマホ版でブラウザの中で動かす部分（ワーカー・Miai の推論・オフライン用のサービスワーカー）。`mobile\web\mikiri\` は Mikiri を WebAssembly にした物 |
| `mobile\mikiri\` | Mikiri（Miai の推論エンジン）を WebAssembly にする手順（`build.sh`）と、Mikiri のライセンス |
| `mobile\py\` | ブラウザの中の Python（Pyodide）から Rust の部品を呼ぶつなぎ |
| `mobile\mjcore\` | Mortal の `libriichi`（Rust。ルール・合法手・向聴数）を WebAssembly にした物のソース。元との違いは `mobile\mjcore\NOTICE.md` |
| `mobile\tools\export_onnx.py` | （昔の）Mortal のモデルを ONNX にする手順。今は `mobile\tests\` の確かめでだけ使う |
| `scripts\` | 作る・確かめるためのスクリプト |
| `tests\` | 自動テスト（点数計算・進行・対局の記録との突き合わせ・Miai のつなぎ） |
| `launcher\`・`起動.cmd` | Windows のパソコンで動かす版の起動用 |

`gh-pages` ブランチが、配っているページそのもの（`scripts\build_mobile.py` が作った `dist\mobile\` の中身）です。

## 作り直す

Windows の PowerShell で、このフォルダの中で動かします。パスはこの PC の置き場所に合わせて `scripts\env.ps1` を直してください
（Python の環境 `.venv`、Rust、キャッシュの置き場所を決めています）。

このリポジトリに入っていないもの（大きい・よそから取ってくるもの）と、その出どころ:

| もの | 置き場所 | 出どころ |
|---|---|---|
| Mortal 本体（ルールの `libriichi` だけ使う） | `vendor\Mortal` | https://github.com/Equim-chan/Mortal （コミット `0cff2b52982be5b1163aa9a62fb01f03ce91e0d2`） |
| Mikiri（PC 版） | `vendor\mikiri` | https://github.com/nanomena/mikiri/releases/tag/v2612 の `Mikiri-2612-win-x64.zip` から `libmikiri_c.dll`・`mikiri.json`・`LICENSE`（`mikiri.json` には、打ち方のモードで使うボット T・S を起動時に足す） |
| Mikiri のソース（スマホ版を作る時だけ） | `vendor\mikiri-src` | `git clone --branch v2612 https://github.com/nanomena/mikiri` |
| Miai のモデル | `models\miai-2612` | 同じリリースの `riichi-4p-2612.safetensors` と `MODEL-LICENSE.txt` |
| 牌の絵の元 | `vendor\riichi-mahjong-tiles` | https://github.com/FluffyStuff/riichi-mahjong-tiles |
| Python の環境 | `.venv` | Python 3.13、mahjong 2.3.0、FastAPI、uvicorn、playwright ほか（PyTorch は要らなくなった） |
| Emscripten 7.0.5（スマホ版を作る時だけ） | | https://github.com/emscripten-core/emsdk |
| Pyodide 314.0.8 | `_cache\mobile-spike\web\pyodide` | https://registry.npmjs.org/pyodide/-/pyodide-314.0.8.tgz |

スマホ版を作る手順:

```
powershell -ExecutionPolicy Bypass -File mobile\mjcore\build.ps1     # mjcore.wasm（Rust → WebAssembly）
bash mobile/mikiri/build.sh                                           # mikiri.wasm（Mikiri → WebAssembly。WSL などの bash で）
python scripts\build_mobile.py                                        # dist\mobile\ に配る形でまとめる
python scripts\mobile_check.py                                        # PC 版と同じ結果になるかを確かめる
python scripts\mobile_offline_check.py                                # 電波なしで半荘が打てるかを確かめる
```

足りないものがあると、`scripts\build_mobile.py` が「何が無いか」と「取り方」を出して止まります。

Windows のパソコンで動かす版（Miai を同じプログラムの中で動かし、ブラウザの画面で打つ）は
`python -m mjcoach.server` で起こします（`vendor\Mortal` の `libriichi` を cargo でビルドし、`vendor\mikiri` と `models\miai-2612` を置いておく必要があります）。

## ライセンス

このリポジトリのソースは **AGPL-3.0-or-later** です（全文は `LICENSE`）。
ルールの部分に Mortal の `libriichi`（AGPL-3.0-or-later）を組み込んで動くので、同じ条件にしています。
Miai のモデルは別のライセンス（Miai Model License 1.0）で、AGPL のソースとは別に、その条件で一緒に配っています。

配っているページに入っているものと、それぞれのライセンス:

| もの | 作者・出どころ | ライセンス |
|---|---|---|
| Miai のモデル riichi-4p-2612（Miai Mahjong by nanomena, https://riichi.miai.moe/ ） | Copyright (c) 2026 nanomena | Miai Model License 1.0（変更なしで同梱） |
| Mikiri v2612（`mikiri.wasm` の元） | nanomena https://github.com/nanomena/mikiri | MIT |
| Mortal の libriichi（`mjcore.wasm` の元） | Equim-chan https://github.com/Equim-chan/Mortal | AGPL-3.0-or-later |
| Pyodide | https://pyodide.org | MPL-2.0（中の CPython は PSF License） |
| mahjong（点数計算） | https://github.com/MahjongRepository/mahjong | MIT |
| 牌の絵 | FluffyStuff https://github.com/FluffyStuff/riichi-mahjong-tiles | CC0 |

全文と細かい出どころは、ページの `licenses/` の中（`licenses/お知らせ.txt` が一覧）にあります。
