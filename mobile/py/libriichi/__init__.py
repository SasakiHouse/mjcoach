"""libriichi の代わり（ブラウザの中の Python = Pyodide 用）。

`from libriichi.state import PlayerState` がそのまま動く。中身は mjcore.wasm（Mortal の libriichi を
pyo3 なしで写した物。mobile/mjcore）を、JavaScript の mobile/web/mjcore.js 経由で呼ぶだけ。
判定・数え方・局面の数字は本物の libriichi と同じ（mobile/tests の突き合わせで確かめた）。

使い方（JavaScript 側）:
    import { loadMjCore, pyBridge } from "./mjcore.js";
    const core = await loadMjCore({ wasmUrl: "mjcore.wasm" });
    pyodide.registerJsModule("mjcore_js", pyBridge(core));
    // このフォルダ（libriichi/）を Pyodide のファイルの中に置き、sys.path に入れる
Python 側から渡すこともできる: `import libriichi; libriichi.use_core(js_obj)`。

本物にあって、ここに無い物: libriichi.mjai.Bot・arena・dataset など（mjcoach が使うのは state だけ）。
"""
from __future__ import annotations

_bridge = None


def use_core(bridge) -> None:
    """JS の pyBridge(core) が返す物を使う（registerJsModule で "mjcore_js" を渡してあれば呼ばなくてよい）。"""
    global _bridge
    _bridge = bridge


def core():
    """JS の橋渡し役。初めて使う時に "mjcore_js" を読み込む。"""
    global _bridge
    if _bridge is None:
        try:
            import mjcore_js  # pyodide.registerJsModule("mjcore_js", pyBridge(core)) で渡した物
        except ImportError as ex:
            raise ImportError(
                "libriichi の代わりを使うには、JavaScript で pyodide.registerJsModule('mjcore_js', pyBridge(core)) を先に呼ぶ"
            ) from ex
        _bridge = mjcore_js
    return _bridge


from . import state  # noqa: E402,F401  （本物と同じく import libriichi だけで libriichi.state が使える）

__all__ = ["state", "use_core", "core"]
