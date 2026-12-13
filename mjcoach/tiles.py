"""牌の書き方の変換。

Mjai の書き方: 1m〜9m, 1p〜9p, 1s〜9s, E S W N P F C, 赤は 5mr 5pr 5sr, 見えない牌は ?
番号は Mortal（libriichi/src/tile.rs）と同じ: 0〜33 が牌、34〜36 が赤 5m/5p/5s。
"""
from __future__ import annotations

MJAI_TILES: list[str] = (
    [f"{n}m" for n in range(1, 10)]
    + [f"{n}p" for n in range(1, 10)]
    + [f"{n}s" for n in range(1, 10)]
    + ["E", "S", "W", "N", "P", "F", "C"]
    + ["5mr", "5pr", "5sr"]
)
TILE_ID: dict[str, int] = {t: i for i, t in enumerate(MJAI_TILES)}
AKA = ("5mr", "5pr", "5sr")
_AKA_BASE = {"5mr": "5m", "5pr": "5p", "5sr": "5s"}
_BASE_AKA = {v: k for k, v in _AKA_BASE.items()}

YAOCHU_34 = (0, 8, 9, 17, 18, 26, 27, 28, 29, 30, 31, 32, 33)
WINDS = ("E", "S", "W", "N")

# 画面や文章で使う日本語の名前
_JI_JA = {"E": "東", "S": "南", "W": "西", "N": "北", "P": "白", "F": "發", "C": "中"}
_SUIT_JA = {"m": "萬", "p": "筒", "s": "索"}


def is_aka(pai: str) -> bool:
    return pai in _AKA_BASE


def deaka(pai: str) -> str:
    return _AKA_BASE.get(pai, pai)


def akaize(pai: str) -> str:
    return _BASE_AKA.get(pai, pai)


def idx34(pai: str) -> int:
    """赤を区別しない 0〜33 の番号。"""
    return TILE_ID[deaka(pai)]


def tile37(pai: str) -> int:
    """赤を区別する 0〜36 の番号（Mortal の行動番号と同じ）。"""
    return TILE_ID[pai]


def from34(i: int) -> str:
    return MJAI_TILES[i]


def is_jihai(pai: str) -> bool:
    return idx34(pai) >= 27


def is_yaochu(pai: str) -> bool:
    return idx34(pai) in YAOCHU_34


def next34(i: int) -> int:
    """ドラ表示牌の番号 → ドラの番号。"""
    if i < 27:
        return (i // 9) * 9 + (i % 9 + 1) % 9
    if i < 31:
        return 27 + (i - 27 + 1) % 4
    return 31 + (i - 31 + 1) % 3


def dora_of(marker: str) -> str:
    return from34(next34(idx34(marker)))


def counts34(tiles: list[str]) -> list[int]:
    c = [0] * 34
    for t in tiles:
        c[idx34(t)] += 1
    return c


def sort_key(pai: str) -> tuple[int, int]:
    """手牌の並べ方。赤 5 は同じ種類の 5 の先頭に置く。"""
    return (idx34(pai), 0 if is_aka(pai) else 1)


def sort_tiles(tiles: list[str]) -> list[str]:
    return sorted(tiles, key=sort_key)


def ja(pai: str) -> str:
    """日本語の名前（例: 5mr → 赤五萬 ではなく 赤5萬）。"""
    b = deaka(pai)
    if b in _JI_JA:
        return _JI_JA[b]
    name = f"{b[0]}{_SUIT_JA[b[1]]}"
    return ("赤" + name) if is_aka(pai) else name


def short(tiles: list[str]) -> str:
    """ログ用の短い書き方（例: 123m 5r5p EE）。"""
    out = []
    for suit in "mps":
        nums = [("0" if is_aka(t) else t[0]) for t in sort_tiles(tiles) if not is_jihai(t) and deaka(t)[1] == suit]
        if nums:
            out.append("".join(nums) + suit)
    ji = [t for t in sort_tiles(tiles) if is_jihai(t)]
    if ji:
        out.append("".join(ji))
    return " ".join(out)


# ---- PyPI の mahjong ライブラリ用（136 枚の番号） ----
# 種類 i の牌は 4*i 〜 4*i+3。赤 5 は 16（5m）, 52（5p）, 88（5s）= その種類の 1 枚目。
_AKA_136 = {"5mr": 16, "5pr": 52, "5sr": 88}


class Alloc136:
    """Mjai の牌を、重ならない 136 番号に割り当てる。"""

    def __init__(self) -> None:
        self.used: set[int] = set()

    def take(self, pai: str) -> int:
        if pai in _AKA_136:
            n = _AKA_136[pai]
            if n in self.used:
                raise ValueError(f"{pai} が 2 枚ある")
            self.used.add(n)
            return n
        base = idx34(pai) * 4
        is_five = pai in ("5m", "5p", "5s")
        for k in range(4):
            n = base + k
            if is_five and k == 0:
                continue  # 1 枚目は赤の番号なので使わない
            if n not in self.used:
                self.used.add(n)
                return n
        raise ValueError(f"{pai} が 5 枚以上ある")

    def take_all(self, tiles: list[str]) -> list[int]:
        return [self.take(t) for t in tiles]
