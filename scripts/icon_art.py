"""スマホ版のアイコンの絵（漆の黒い地に、象牙の牌を正面に。牌の面に行書の「中」を彫って朱を差す）。

書体（フォント）は使わない。「中」は筆先（斜めに置いた楕円）をベジェ曲線の芯に沿って太さを変えながら
押して描くので、どの PC・クラウドで作っても同じ絵になる。
- 口は角を丸め、右の縦画から下の横画へ一筆でつなぐ（行書の運び）
- 真ん中の縦画は太い入りから勢いよく下へ長く抜き（懸針）、抜きに筆のかすれを入れる
自前で描いた絵（どこかの絵・ロゴは使わない）。scripts\\mobile_pwa.py の make_icons が呼ぶ。
"""
from __future__ import annotations

import math
import random

from PIL import Image, ImageChops, ImageDraw, ImageFilter

RED, RED_D, RED_L = (200, 20, 34), (110, 6, 16), (255, 140, 140)   # 朱・彫りの影・縁の光
BG_IN, BG_OUT = (70, 22, 26), (10, 8, 10)                            # 地: 漆の黒（上の方が赤み）


# ---------------------------------------------------------------- 「中」の字（筆で書く）
SS = 4
BW, BH = 1000.0, 1080.0
TOP, BOT = -40.0, 1200.0   # 描く範囲。真ん中の縦画は口の箱（0〜1080）から上へ 40、下へ 120 はみ出す
NIB_ANGLE = math.radians(42)   # 筆先の向き（左上→右下）
NIB_RATIO = 0.62


def _bez(p0, p1, p2, p3, n=60):
    out = []
    for i in range(n + 1):
        t = i / n
        u = 1 - t
        out.append((u ** 3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t ** 3 * p3[0],
                    u ** 3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t ** 3 * p3[1]))
    return out


def _path(start, segs):
    pts = [start]
    cur = start
    for s in segs:
        if len(s) == 1:
            pts.append(s[0]); cur = s[0]
        else:
            pts += _bez(cur, *s)[1:]; cur = s[-1]
    return pts


def _resample(pts, step):
    out = [pts[0]]
    acc = 0.0
    for a, b in zip(pts, pts[1:]):
        seg = math.dist(a, b)
        if seg == 0:
            continue
        d = step - acc
        while d <= seg:
            t = d / seg
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
            d += step
        acc = seg - (d - step)
    out.append(pts[-1])
    return out


def _interp(keys, t):
    for (t0, w0), (t1, w1) in zip(keys, keys[1:]):
        if t0 <= t <= t1:
            u = (t - t0) / (t1 - t0) if t1 > t0 else 0
            u = u * u * (3 - 2 * u)
            return w0 + (w1 - w0) * u
    return keys[-1][1]


def _stamp(d, x, y, w, ratio=NIB_RATIO, ang=NIB_ANGLE):
    a, b = w / 2, w * ratio / 2
    ca, sa = math.cos(ang), math.sin(ang)
    pts = []
    for i in range(20):
        th = 2 * math.pi * i / 20
        ex, ey = a * math.cos(th), b * math.sin(th)
        pts.append((x + ex * ca - ey * sa, y + ex * sa + ey * ca))
    d.polygon(pts, fill=255)


# (芯の線, 太さの変化 [(位置0〜1, 太さ)], かすれを入れるか)
STROKES = [
    # 1. 口の左の縦画: 押さえて入り、少し内へ寄りながら下へ。軽く止める
    (((196, 262), [((206, 380), (214, 520), (226, 640))]),
     [(0, 118), (0.12, 92), (0.7, 78), (0.93, 70), (1, 48)], False),
    # 遊糸: 左の縦画の終わりから、上の横画の入りへ戻る細い糸
    (((226, 640), [((250, 560), (238, 380), (232, 300))]),
     [(0, 14), (0.5, 9), (1, 12)], False),
    # 2. 横画 → 丸い肩 → 右の縦画 → そのまま左へ折り返して下の横画
    (((226, 296), [((420, 278), (620, 252), (770, 244)),
                   ((842, 240), (872, 270), (862, 340)),
                   ((852, 450), (846, 560), (832, 618)),
                   ((820, 664), (780, 660), (720, 656)),
                   ((560, 650), (380, 654), (250, 666))]),
     [(0, 70), (0.06, 60), (0.38, 54), (0.45, 92), (0.52, 96), (0.7, 84),
      (0.78, 72), (0.84, 56), (0.95, 46), (1, 52)], False),
    # 4. 真ん中の縦画: 太く押さえて入り、口を貫いて下へ長く抜く（懸針）
    (((508, 6), [((528, 130), (530, 420), (532, 700)),
                 ((534, 900), (538, 1040), (542, 1180))]),
     [(0, 150), (0.05, 118), (0.15, 100), (0.55, 92), (0.72, 80),
      (0.86, 52), (0.95, 22), (1, 4)], True),
]


def _kasure(m, pts, widths, start_frac, rnd):
    """抜きの部分に、筆がかすれた細い筋を入れる。"""
    n = len(pts)
    cut = Image.new("L", m.size, 0)
    d = ImageDraw.Draw(cut)
    for k in range(3):
        off = rnd.uniform(-0.22, 0.22)
        s = int(n * (start_frac + rnd.uniform(0, 0.08)))
        e = int(n * rnd.uniform(0.9, 0.97))
        line = []
        for i in range(s, e):
            (x0, y0), (x1, y1) = pts[i], pts[min(i + 1, n - 1)]
            dx, dy = x1 - x0, y1 - y0
            L = math.hypot(dx, dy) or 1
            nx, ny = -dy / L, dx / L
            line.append((x0 + nx * off * widths[i], y0 + ny * off * widths[i]))
        if len(line) > 2:
            d.line(line, fill=255, width=max(2, int(widths[s] * 0.05)))
    return ImageChops.subtract(m, cut)


def chun_mask(w: float, h: float, weight: float = 1.0) -> Image.Image:
    W, H = int(w * SS), int(h * SS)
    sx, sy = W / BW, H / (BOT - TOP)
    m = Image.new("L", (W, H), 0)
    rnd = random.Random(26)
    for (start, segs), keys, kas in STROKES:
        raw = [(x * sx, (y - TOP) * sy) for x, y in _path(start, segs)]
        pts = _resample(raw, max(1.0, SS * 0.5))
        n = len(pts)
        widths = [_interp(keys, i / max(1, n - 1)) * sx * weight for i in range(n)]
        layer = Image.new("L", (W, H), 0)
        d = ImageDraw.Draw(layer)
        for (x, y), wd in zip(pts, widths):
            _stamp(d, x, y, wd)
        if kas:
            layer = _kasure(layer, pts, widths, 0.80, rnd)
        m = ImageChops.lighter(m, layer)
    # 押し跡のでこぼこをならす
    m = m.filter(ImageFilter.GaussianBlur(SS * 1.2)).point(lambda v: 255 if v > 118 else 0)
    m = m.filter(ImageFilter.GaussianBlur(SS * 0.35))
    return m.resize((int(w), int(h)), Image.LANCZOS)




# ---------------------------------------------------------------- 彫った字・牌・影・地
def paint_glyph(img: Image.Image, box: tuple[float, float, float, float], color, dark, light, weight: float = 1.0,
                engrave: bool = True) -> None:
    """彫り込んで色を差した字: 内側の影（左上）・本体・縁の光（右下）。"""
    x0, y0, x1, y1 = box
    m = chun_mask(x1 - x0, y1 - y0, weight)
    full = Image.new("L", img.size, 0)
    full.paste(m, (int(x0), int(y0)))
    if engrave:
        off = max(2, int((x1 - x0) * 0.012))
        # 縁の光（字の右下に細く）
        lit = ImageChops.subtract(ImageChops.offset(full, off, off), full)
        img.paste(Image.new("RGBA", img.size, light + (255,)), (0, 0), lit.filter(ImageFilter.GaussianBlur(off * 0.4)))
    img.paste(Image.new("RGBA", img.size, color + (255,)), (0, 0), full)
    if engrave:
        # 彫りの影（字の中の左上が暗い）
        inner = ImageChops.subtract(full, ImageChops.offset(full, off * 2, off * 2))
        inner = inner.filter(ImageFilter.GaussianBlur(off))
        inner = ImageChops.multiply(inner, full)
        img.paste(Image.new("RGBA", img.size, dark + (255,)), (0, 0), inner)


def tile(img: Image.Image, box, face=(250, 246, 232), face_dark=(226, 216, 190), side=(212, 200, 168),
         back=(18, 104, 84), back_dark=(10, 66, 54), depth=0.11, radius=0.13, gloss=True) -> tuple:
    """正面から見た牌（面・厚み・裏の層）。面の箱を返す。"""
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    r = w * radius
    t = h * depth
    d = ImageDraw.Draw(img)
    # 裏（緑）の層
    d.rounded_rectangle([x0, y0 + t, x1, y1 + t], r, fill=back_dark)
    d.rounded_rectangle([x0, y0 + t * 0.62, x1, y1 + t * 0.85], r, fill=back)
    # 象牙の層（厚み）
    d.rounded_rectangle([x0, y0 + t * 0.12, x1, y1 + t * 0.42], r, fill=side)
    # 面（上から下へ少し暗くなる）
    facei = Image.new("RGBA", img.size, (0, 0, 0, 0))
    g = Image.new("RGBA", (1, 256))
    for i in range(256):
        k = i / 255
        g.putpixel((0, i), tuple(int(a + (b - a) * k ** 1.6) for a, b in zip(face, face_dark)) + (255,))
    g = g.resize((int(w), int(h)))
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([x0, y0, x1, y1], r, fill=255)
    facei.paste(g, (int(x0), int(y0)))
    img.paste(facei, (0, 0), mask)
    if gloss:
        # 上の方の光沢（斜めの帯）
        gl = Image.new("L", img.size, 0)
        gd = ImageDraw.Draw(gl)
        gd.polygon([(x0, y0), (x0 + w * 0.95, y0), (x0, y0 + h * 0.42)], fill=70)
        gl = ImageChops.multiply(gl.filter(ImageFilter.GaussianBlur(w * 0.05)), mask)
        img.paste(Image.new("RGBA", img.size, (255, 255, 255, 255)), (0, 0), gl)
        # 面の縁の細い光
        edge = Image.new("L", img.size, 0)
        ImageDraw.Draw(edge).rounded_rectangle([x0, y0, x1, y1], r, outline=160, width=max(2, int(w * 0.012)))
        img.paste(Image.new("RGBA", img.size, (255, 255, 255, 255)), (0, 0), edge.filter(ImageFilter.GaussianBlur(1.5)))
    return (x0, y0, x1, y1)


def shadow(img: Image.Image, box, r, dx, dy, blur, alpha=150, angle=0.0) -> None:
    x0, y0, x1, y1 = box
    sh = Image.new("L", img.size, 0)
    ImageDraw.Draw(sh).rounded_rectangle([x0 + dx, y0 + dy, x1 + dx, y1 + dy], r, fill=alpha)
    if angle:
        sh = sh.rotate(angle, resample=Image.BICUBIC, center=((x0 + x1) / 2, (y0 + y1) / 2))
    sh = sh.filter(ImageFilter.GaussianBlur(blur))
    img.paste(Image.new("RGBA", img.size, (0, 0, 0, 255)), (0, 0), sh)


def radial(size, inner, outer, cx=0.5, cy=0.4, spread=1.0) -> Image.Image:
    img = Image.new("RGBA", (size, size), outer + (255,))
    d = ImageDraw.Draw(img)
    n = 90
    for i in range(n):
        k = i / (n - 1)
        rr = size * spread * (1 - k) + size * 0.02
        c = tuple(int(a + (b - a) * k ** 1.3) for a, b in zip(outer, inner))
        d.ellipse([size * cx - rr, size * cy - rr, size * cx + rr, size * cy + rr], fill=c + (255,))
    return img.filter(ImageFilter.GaussianBlur(size // 50))



# ---------------------------------------------------------------- 絵
def draw(size: int, scale: float = 1.0) -> Image.Image:
    """size 四方の絵（角は丸めない。丸めるのは端末の側）。scale < 1 で、地はそのままに牌を小さく置く
    （Android の型抜き用 maskable）。"""
    S = 1024
    img = radial(S, BG_IN, BG_OUT, cy=0.36, spread=0.95)
    tw, th = S * 0.60 * scale, S * 0.80 * scale
    x0 = (S - tw) / 2
    y0 = S * 0.055 + (S * 0.80 - th) * 0.45
    shadow(img, (x0, y0, x0 + tw, y0 + th), tw * 0.13, 0, th * 0.10, tw * 0.07, 170)
    fx0, fy0, fx1, fy1 = tile(img, (x0, y0, x0 + tw, y0 + th))
    gw = tw * 0.70
    h0 = gw * 1.08                       # 口の箱（1080 の単位）の高さ
    gy = fy0 + th * 0.5 - h0 * 0.47
    top, bot = gy + h0 * (TOP / 1080), gy + h0 * (BOT / 1080)
    paint_glyph(img, ((S - gw) / 2, top, (S + gw) / 2, bot), RED, RED_D, RED_L)
    return img.convert("RGB").resize((size, size), Image.LANCZOS)
