"""NexoFlow Academy. Render the simulated Métricas teaching interface in native pixels."""

import functools
import json
import math
import subprocess as sp
import sys
from pathlib import Path

import numpy as np
import skia as sk

W, H = 1920, 1080
F = 25
navy = "091e3d"
blue = "0750ef"
mint = "6df2cd"
ink = "14253f"
muted = "455c78"
white = "ffffff"
line = "d7e1f0"
pale = "e8f1ff"
teal = "007565"
bg = "f2f6fc"


def inter(style):
    file = sp.check_output(
        ["fc-match", "-f", "%{file}", "Inter:style=" + style], text=True
    )
    face = sk.Typeface.MakeFromFile(file)
    if (
        face is None
        or face.getFamilyName() != "Inter"
        or face.isBold() != (style == "Bold")
    ):
        raise ValueError("Instale as fontes estáticas Inter Regular e Bold.")
    return face


face = [inter("Regular"), inter("Bold")]
buf = np.empty((H, W, 4), dtype="uint8")
surface = sk.Surface(buf, colorType=sk.ColorType.kBGRA_8888_ColorType)
c = surface.getCanvas()


def color(h):
    return 0xFF000000 | int(h, 16)


@functools.lru_cache(None)
def paint(co, s=0):
    p = sk.Paint(Color=color(co), AntiAlias=True)
    if s:
        p.setStyle(sk.Paint.kStroke_Style)
        p.setStrokeWidth(s)
        p.setStrokeCap(sk.Paint.kRound_Cap)
    return p


def box(x, y, w, h, r, col, stroke=0):
    if w > 0 and h > 0:
        c.drawRoundRect(sk.Rect.MakeXYWH(x, y, w, h), r, r, paint(col, stroke))


def circle(x, y, r, col, s=0):
    if r > 0:
        c.drawCircle(x, y, r, paint(col, s))


def stroke(x, y, a, b, col, w=3):
    c.drawLine(x, y, a, b, paint(col, w))


def poly(points, col):
    p = sk.Path()
    p.moveTo(*points[0])
    for pt in points[1:]:
        p.lineTo(*pt)
    p.close()
    c.drawPath(p, paint(col))


@functools.lru_cache(250)
def font(s, b):
    f = sk.Font(face[b], s)
    f.setEdging(sk.Font.Edging.kAntiAlias)
    f.setSubpixel(True)
    f.setHinting(sk.FontHinting.kNone)
    return f


def text(x, y, s, sz=32, co=ink, b=0, width=1800, align=0):
    s = str(s)
    f = font(sz, b)
    w = f.measureText(s)
    if w > width:
        sz = max(10, int(sz * width / w) - 1)
        f = font(sz, b)
        w = f.measureText(s)
    c.drawString(s, x - w * align, y + sz * 0.35, f, paint(co))


def ramp(x):
    return min(1, max(0, x))


def e(x):
    x = ramp(x)
    return x * x * (3 - 2 * x)


def ease(x):
    return 1 - (1 - ramp(x)) ** 4


def mix(a, b, t):
    return a + (b - a) * t


def pt(a, b, t):
    return tuple(mix(x, y, t) for x, y in zip(a, b, strict=True))


def bubble(x, y, label, active=False, w=210):
    box(x, y, w, 64, 13, blue if active else white)
    box(x, y, w, 64, 13, blue if active else line, 2)
    text(x + w / 2, y + 31, label, 27, white if active else ink, 1, w - 26, 0.5)


def arrow(x, y, age):
    c.save()
    c.translate(x, y)
    k = 1 - 0.17 * e(age / 0.13) * e((0.33 - age) / 0.2)
    c.scale(k, k)
    if 0 < age < 0.63:
        r = e(age / 0.63)
        circle(0, 0, 12 + 48 * r, blue, 6 * (1 - r) + 0.25)
    pts = [(0, 0), (9, 59), (23, 44), (39, 68), (51, 60), (35, 36), (56, 32)]
    poly(pts, white)
    c.translate(5, 7)
    c.scale(0.79, 0.79)
    poly(pts, blue)
    c.restore()


def move(targets, t):
    xy = (1580, 735)
    age = -100
    for end, p in targets:
        duration = min(1.12, max(0.46, math.dist(xy, p) / 660))
        if t < end - duration:
            break
        q = e((t - end + duration) / duration)
        xy = pt(xy, p, q)
        xy = (xy[0], xy[1] - math.sin(math.pi * q) * 52)
        age = t - end
    return xy, age


def ring(x, y, r, percent, t):
    circle(x, y, r, "e0e9fa", 32)
    if t > 0:
        c.drawArc(
            sk.Rect.MakeXYWH(x - r, y - r, r * 2, r * 2),
            -90,
            360 * percent * ease(t),
            False,
            paint(blue, 32),
        )
    text(
        x,
        y,
        f"{round(percent * 100, 1):g}%".replace(".", ","),
        49,
        ink,
        1,
        r * 1.6,
        0.5,
    )


def focus(x, y, w, h, q):
    if q > 0:
        z = 12 * (1 - e(q))
        box(x - z, y - z, w + 2 * z, h + 2 * z, 18, blue, 4)


def currency(v):
    return "R$ " + f"{v:,}".replace(",", ".")


def intro(i, lesson, t):
    box(0, 0, 1920, 1080, 0, navy)
    q = ease(t / 1.05)
    for k in range(4):
        c.save()
        c.translate(1520, 504)
        c.rotate(22 * k + 42 * q + i * 11)
        col = [blue, "288afe", mint, "c3e4ff"][k]
        dist = (1 - ease((t - 0.10 * k) / 0.98)) * 720
        if i % 3 == 0:
            box(-190, -290 - dist, 380, 156, 78, col)
        elif i % 3 == 1:
            box(-175, -298 - dist, 346, 165, 26, col)
        else:
            circle(45, 190 + dist, 112, col)
        c.restore()
    circle(1520, 504, 130, navy)
    text(1520, 504, lesson["id"], 112, white, 1, 225, 0.5)
    text(120, 219, "NexoFlow", 51, white, 1)
    text(390, 219, "Academy", 51, mint)
    text(120, 444 + 55 * (1 - q), lesson["title"], 102, white, 1, 1000)
    box(120, 555, 920 * q, 5, 2, blue)
    text(120, 642, lesson["question"], 50, "d3e5ff", 0, 1030)
    text(
        120,
        875,
        "MÉTRICAS    /    DELIVERY                                      DADOS SIMULADOS",
        26,
        mint,
        1,
    )


def header(lesson, j, n, at, t):
    c.clear(color(bg))
    box(0, 0, W, 98, 0, navy)
    text(70, 48, "NexoFlow", 39, white, 1)
    text(280, 48, "Métricas", 39, mint)
    text(530, 48, "Delivery", 31, "b6ceef")
    text(1255, 49, "DADOS SIMULADOS", 23, mint, 1)
    box(1545, 18, 152, 61, 13, "18385f")
    text(1620, 48, "?   Ajuda", 26, white, 1, 140, 0.5)
    text(1828, 48, lesson["id"] + " / 11", 27, white, 1, 135, 0.5)
    box(0, 98, W, 87, 0, white)
    text(76, 143, "Operação", 27, muted, 0)
    text(251, 144, "›", 36, muted)
    text(295, 143, lesson["title"], 33, blue, 1)
    text(1272, 143, "Segmento", 26, muted)
    text(1490, 143, "FarmaLíder", 29, ink, 1)
    text(1740, 143, "01 a 07/06", 25, muted)
    stroke(0, 184, W, 184, line, 2)
    box(0, 973, W, 107, 0, navy)
    text(78, 1024, "ACADEMY", 24, mint, 1)
    text(272, 1024, lesson["title"], 28, white, 1, 570)
    for a in range(n):
        x = 1010 + 65 * a
        box(x, 1020, 54, 8, 4, "325174")
        if a <= j:
            box(x, 1020, 54 * (1 if a < j else at), 8, 4, mint)
    text(1844, 1024, f"{j + 1:02} / {n}", 25, white, 1, 120, 1)


def frame(title, tag=""):
    box(74, 232, 1772, 674, 29, white)
    box(74, 232, 1772, 674, 29, line, 2)
    text(132, 299, title, 43, ink, 1, 1210)
    if tag:
        text(1784, 300, tag, 27, teal, 1, 420, 1)


def cards(title, items, t, active=0, delay=2.4):
    frame(title)
    w = (1672 - (len(items) - 1) * 24) / len(items)
    targets = []
    for k, (label, v) in enumerate(items):
        x = 124 + (w + 24) * k
        q = ease((t - 0.11 * k) / 0.67)
        y = 404 + round((1 - q) * 64)
        isactive = k == active or (k == active + 1 and t > delay)
        box(x, y, w, 304, 22, pale if isactive else bg)
        box(x, y, w, 304, 22, blue if isactive else line, 3 if isactive else 2)
        box(x + 35, y + 36, 52, 52, 13, blue if isactive else "d0dcf2")
        for m, h in enumerate([13, 25, 19]):
            box(x + 46 + 11 * m, y + 75 - h, 6, h, 2, white if isactive else muted)
        text(x + 36, y + 137, label, 34, muted, 0, w - 66)
        text(x + 36, y + 221, v, 72, ink, 1, w - 60)
        if k in (active, active + 1):
            targets.append((1.3 + (k - active) * delay, (x + w * 0.69, y + 235)))
    return targets


def calc(title, a, op, b, answer, explain, t, span):
    frame(title, "EXEMPLO")
    for k, (s, x, w) in enumerate(
        [
            (a, 128, 402),
            (op, 543, 91),
            (b, 647, 399),
            ("=", 1056, 91),
            (answer, 1156, 623),
        ]
    ):
        q = ease((t - [0.1, 1.15, 1.5, span * 0.43, span * 0.49][k]) / 0.62)
        if q <= 0:
            continue
        y = 445 + 65 * (1 - q)
        if k % 2 == 0:
            box(x, y, w, 188, 24, navy if k == 4 else pale)
        if k == 4:
            c.save()
            c.clipRect(sk.Rect.MakeXYWH(x, y, w * q, 190))
        text(
            x + w / 2,
            y + 94,
            s,
            71 if k == 4 else 60,
            mint if k == 4 else ink,
            1,
            w - 35,
            0.5,
        )
        if k == 4:
            c.restore()
    q = e((t - span * 0.53) / 0.85)
    box(1177, 664, q * 581, 7, 3, "0abda6")
    if q > 0.2:
        text(960, 769 + 30 * (1 - q), explain, 39, muted, 0, 1550, 0.5)
    return []


def chart(title, rows, t, mark=0):
    frame(title)
    maxi = max(x[1] for x in rows)
    for a, (label, val, display) in enumerate(rows):
        step = 448 / len(rows)
        y = 386 + (a + 0.5) * step
        text(138, y, label, 34, ink, 1 if a == mark else 0, 428)
        box(611, y - 19, 890, 38, 16, bg)
        length = 890 * val / maxi * ease((t - 0.15 * a) / 1.2)
        box(611, y - 19, length, 38, 16, blue if a == mark else "71a6ff")
        text(1780, y, display, 35, blue if a == mark else ink, 1, 234, 1)
    return [(1.6, (1520, 386 + (mark + 0.5) * 448 / len(rows)))]


def linechart(t, switch=False):
    frame("Evolução diária")
    q = e((t - 1.2) / 0.74) if switch else 0
    bubble(1240, 267, "Faturamento", q < 0.5, 300)
    bubble(1556, 267, "Pedidos", q >= 0.5, 216)
    values = [950, 1390, 1340, 1600, 1790, 1580, 850]
    orders = [10, 14, 12, 18, 16, 20, 10]
    for y in [442, 545, 648, 751]:
        stroke(170, y, 1754, y, line, 2)
    pts = [
        (198 + 251 * k, 765 - 290 * mix((v - 750) / 1100, (orders[k] - 8) / 12, q))
        for k, v in enumerate(values)
    ]
    for k, (x, y) in enumerate(pts):
        text(x, 805, f"0{k + 1}/06", 28, muted, 0, 155, 0.5)
        if k:
            a, b = pts[k - 1]
            z = e((t - 0.136 * k) / 0.41) if not switch else 1
            if z:
                stroke(a, b, mix(a, x, z), mix(b, y, z), blue, 7)
    for k, (x, y) in enumerate(pts):
        if t > k * 0.14 or switch:
            circle(x, y, 12, blue)
            circle(x, y, 5, white)
            if k == (5 if q > 0.5 else 4):
                box(x - 121, y - 85, 242, 60, 15, navy)
                text(
                    x,
                    y - 55,
                    "20 pedidos" if q > 0.5 else "R$ 1.790",
                    30,
                    mint,
                    1,
                    214,
                    0.5,
                )
    return [(1.2, (1670, 312)), (3.2, (1480, 499))] if switch else [(2.2, (1236, 492))]


def table(title, cols, rows, t, idx=0, sel=0, sort=None, tag=""):
    frame(title, tag)
    w = 1640 / len(cols)
    step = min(86, 385 / len(rows))
    x0 = 140
    box(118, 364, 1684, 81, 14, bg)
    for k, label in enumerate(cols):
        text(x0 + k * w, 404, label, 31, blue if k == sel else muted, 1, w - 22)
        if k == sel:
            box(x0 + k * w, 433, min(w - 20, 140) * ease(t / 0.6), 5, 3, blue)
    for a, row in enumerate(rows):
        k = a
        if sort:
            b = sort[0].index(a)
            k = mix(a, b, e((t - 1.23) / 0.68))
            if len(sort) > 1:
                k = mix(k, sort[1].index(a), e((t - 5.33) / 0.72))
        y = 453 + k * step
        active = a == idx if isinstance(idx, int) else a in idx
        box(118, y, 1684, step - 3, 9, pale if active else white)
        for col, val in enumerate(row):
            text(
                x0 + w * col,
                y + step / 2,
                val,
                31,
                blue if active and col == sel else ink,
                1 if active else 0,
                w - 21,
            )
        stroke(126, y + step - 2, 1791, y + step - 2, line, 1)
    return (
        [
            (1.18, (x0 + w * sel + 115, 416)),
            (5.3, (x0 + w * (2 if sel == 1 else 1) + 92, 415)),
        ]
        if sort and len(sort) > 1
        else [
            (1.18, (x0 + w * sel + 86, 416)),
            (
                2.35,
                (
                    x0 + w * sel + 112,
                    490 + (idx if isinstance(idx, int) else idx[0]) * step,
                ),
            ),
        ]
    )


def form(title, t, fields, action, typing=-1, delay=2.3, info="", opts=None):
    frame(title)
    w = 1270 / len(fields)
    for k, (label, val) in enumerate(fields):
        x = 137 + w * k
        text(x, 417, label, 28, muted, 1, w - 42)
        box(x, 470, w - 36, 105, 14, white)
        box(x, 470, w - 36, 105, 14, blue if k == typing else "8d9fba", 3)
        v = val if k != typing else val[: int(len(val) * ramp((t - 0.8) / 1.35))]
        text(x + 28, 522, v, 35, ink, 0, w - 96)
        if k == typing and 0.4 < t < 2.4:
            stroke(
                x + 31 + font(35, 0).measureText(v),
                500,
                x + 31 + font(35, 0).measureText(v),
                543,
                blue,
            )
    bubble(1414, 490, action, t < delay or t > delay + 0.16, 344)
    if opts:
        box(135, 578, 520, 266, 15, "f8fbff")
        box(135, 578, 520, 266, 15, line, 2)
        for k, s in enumerate(opts):
            if k == min(int(t * 0.72), len(opts) - 1):
                box(144, 590 + k * 81, 500, 76, 13, pale)
            text(170, 625 + k * 81, s, 31, ink)
    elif info:
        if t > delay:
            box(137, 657, 1620 * ease((t - delay) / 0.52), 109, 16, "e0f8f1")
            if t > delay + 0.34:
                text(172, 710, info, 33, teal, 1, 1490)
    return (
        [(k * 0.9 + 0.55, (188 + w * k, 537)) for k in range(len(fields))]
        + [(delay, (1590, 535))]
        if not opts
        else [(1, (312, 527)), (3.4, (410, 797))]
    )


def percent(title, val, items, t):
    frame(title)
    ring(460, 617, 177, val, e((t - 0.4) / 1.8))
    for k, (a, b) in enumerate(items):
        y = 458 + 146 * k
        x = 804 + 110 * (1 - ease((t - 0.28 * k) / 0.72))
        text(x, y, a, 31, muted, 0, 850)
        text(x, y + 63, b, 47, ink, 1, 860)
    return [(2.6, (608, 708))]


def helpdrawer(lesson, t):
    frame(lesson["title"])
    box(132, 404, 850, 245, 22, bg)
    text(174, 469, "Dúvidas sobre o relatório?", 39, ink, 1)
    text(174, 551, "Abra a Ajuda para consultar o Manual.", 33, muted)
    q = e((t - 0.78) / 0.54)
    x = 1920 - 850 * q
    box(x, 185, 850, 782, 0, white)
    stroke(x, 185, x, 965, line)
    text(x + 59, 258, "Ajuda do Métricas", 38, ink, 1)
    text(x + 59, 350, "Você está em " + lesson["title"] + ".", 29, muted, 0, 732)
    for k, s in enumerate(["Manual do NexoFlow", "Academy", "Problemas comuns"]):
        y = 426 + k * 139
        box(x + 52, y, 740, 108, 20, pale if not k else bg)
        text(x + 95, y + 54, s, 33, blue if not k else ink, 1)
        text(x + 725, y + 54, "›", 40, blue)
    if t > 2.28:
        box(x + 52, 561, 740, 330, 15, white)
        text(x + 82, 618, lesson["title"], 37, ink, 1, 683)
        import textwrap

        for a, s in enumerate(textwrap.wrap(lesson["goal"], 37)):
            text(x + 82, 693 + a * 54, s, 31, muted, 0, 659)
    return [(0.74, (1622, 54)), (2.25, (1465, 490))]


sales = [
    [f"0{k + 1}/06", str(q), currency(a - q * 5), currency(q * 5), currency(a)]
    for k, (q, a) in enumerate(
        zip(
            [10, 14, 12, 18, 16, 20, 10],
            [950, 1390, 1340, 1600, 1790, 1580, 850],
            strict=True,
        )
    )
]
product = [
    ["Sabonete líquido", "001", "60", "R$ 600"],
    ["Creme hidratante", "002", "54", "R$ 2.700"],
    ["Protetor solar", "003", "45", "R$ 4.500"],
    ["Shampoo suave", "004", "30", "R$ 600"],
    ["Escova dental", "005", "27", "R$ 450"],
]


def demo(i, j, t, d, lesson):
    def cs(title, *items, active=0):
        return cards(title, items, t, active)

    def tb(title, cols, rows, idx=0, sel=0, sort=None, tag=""):
        return table(title, cols.split("|"), rows, t, idx, sel, sort, tag)

    def ca(title, a, op, b, v, desc):
        return calc(title, a, op, b, v, desc, t, d)

    def fm(title, fields, action, typing=-1, delay=2.5, info="", opts=None):
        return form(title, t, fields, action, typing, delay, info, opts)

    def week():
        return fm(
            lesson["title"],
            [
                ("Período", "Esta semana"),
                ("Início", "01/06/2026"),
                ("Fim", "07/06/2026"),
            ],
            "Aplicar período",
            -1,
            3.05,
            "01/06 a 07/06    •    "
            + ("Fuso da conta de anúncios" if i in [7, 8] else "FarmaLíder"),
        )

    def salesby(index=4, col=4, order=False):
        return tb(
            "Vendas por dia",
            "Dia|Pedidos|Produtos|Frete|Faturamento",
            sales,
            index,
            col,
            [[4, 3, 5, 1, 2, 0, 6], [5, 3, 4, 1, 2, 0, 6]] if order else None,
        )

    if j == len(lesson["segments"]) - 1:
        return helpdrawer(lesson, t)
    if (i == 1 and j == 2) or (i not in (1, 11) and j == 1):
        return week()
    if i in (1, 2):
        if i == 1 and j == 1:
            return cs(
                "Confira a operação",
                ("Segmento", "FarmaLíder"),
                ("Ambiente", "Homologação"),
            )
        if (i, j) in [(1, 3), (2, 2)]:
            return cs(
                "Resultados da semana",
                ("Faturamento", "R$ 9.500"),
                ("Pedidos válidos", "100"),
                ("Ticket médio", "R$ 95"),
            )
        if j == 4 or (i == 2 and j == 6):
            return ca(
                "Ticket médio",
                "R$ 9.500",
                "÷",
                "100",
                "R$ 95",
                "Faturamento da semana dividido pelos pedidos válidos",
            )
        if (i, j) in [(1, 6), (2, 7)]:
            return cs(
                "Cobertura do período",
                ("Data de referência", "07/06"),
                ("Antes de comparar", "Confira a atualização"),
            )
        if i == 1 and j != 7:
            return linechart(t, j == 9)
        if i == 2 and j == 3:
            return ca(
                "Composição do faturamento",
                "R$ 9.000",
                "+",
                "R$ 500",
                "R$ 9.500",
                "Produtos + frete",
            )
        return salesby([4, 5] if j == 9 else 4, 2 if j == 5 else 4, j == 9)
    if i == 3:
        if j in (0, 2):
            return cs(
                "Meus clientes",
                ("Clientes que compraram", "80"),
                ("Pedidos", "100"),
                ("Receita com frete", "R$ 9.500"),
            )
        if j == 3:
            return ca(
                "Pedidos por cliente",
                "100",
                "÷",
                "80",
                "1,25",
                "Pedidos divididos pelo número de compradores",
            )
        if j == 4:
            return ca(
                "Receita média por cliente",
                "R$ 9.500",
                "÷",
                "80",
                "R$ 118,75",
                "O valor considera todas as compras de cada pessoa.",
            )
        if j == 5:
            return cs(
                "Duas formas de calcular a média",
                ("Por pedido", "R$ 95,00"),
                ("Por cliente", "R$ 118,75"),
            )
        if j == 6:
            return percent(
                "Clientes recorrentes",
                0.25,
                [
                    ("Já tinham comprado antes", "20 clientes"),
                    ("Total de compradores", "80 clientes"),
                    ("Recorrência", "1 em cada 4"),
                ],
                t,
            )
        if j == 9:
            return week()
        return tb(
            "Clientes de destaque" if j == 7 else "Quem comprou no período",
            "Cliente|Pedidos|Receita|Última compra",
            [
                ["Cliente 01", "2", "R$ 190", "05/06"],
                ["Cliente 02", "1", "R$ 260", "03/06"],
                ["Cliente 03", "2", "R$ 180", "06/06"],
            ],
            0,
            1 if j == 7 else 3,
            [[0, 2, 1], [1, 0, 2]] if j == 7 else None,
        )
    if i == 4:
        if j == 2:
            return cs("Resumo por cliente", ("Clientes", "80"), ("Pedidos", "100"))
        if j in (3, 8):
            return fm(
                "Pedidos e produtos por cliente",
                [("Nome do cliente", "Cliente 01" if j == 3 or t < 2.5 else "")],
                "Pesquisar" if j == 3 else "Limpar pesquisa",
                0 if j == 3 else -1,
                2.5,
                "2 pedidos encontrados"
                if j == 3
                else "Página 1     •     Próxima página",
            )
        if j == 9:
            return ca(
                "Compras do mesmo cliente",
                "R$ 95",
                "+",
                "R$ 95",
                "R$ 190",
                "Compare a soma com Meus clientes no mesmo período.",
            )
        return tb(
            "Pedidos e produtos por cliente",
            "Cliente|Emissão|Referência|Quantidade|Valor",
            [
                ["Cliente 01", "05/06", "DEMO-100", "1", "R$ 95"],
                ["Cliente 01", "05/06", "DEMO-101", "1", "R$ 95"],
            ],
            [0, 1],
            3 if j == 6 else 2 if j in (5, 7) else 4,
            tag="2 pedidos",
        )
    if i == 5:
        if j == 2:
            return cs(
                "Produtos mais vendidos",
                ("Receita sem frete", "R$ 9.000"),
                ("Unidades", "231"),
                ("Produtos", "6"),
            )
        if j in (0, 3):
            return chart(
                "5 mais vendidos por unidades",
                [(row[0], int(row[2]), row[2]) for row in product],
                t,
            )
        if j == 7:
            return fm(
                "Ranking por unidades",
                [("Buscar no ranking", "sabonete" if t < 4.6 else "")],
                "Limpar pesquisa",
                0,
                4.6,
                (
                    "Sabonete líquido     •     60 unidades     •     R$ 600"
                    if t < 5.5
                    else "Ranking completo"
                ),
            )
        if j == 9:
            return cs(
                "Produtos para conferir",
                ("Maior volume", "Sabonete líquido"),
                ("Maior receita", "Protetor solar"),
            )
        return (
            tb(
                "Ranking por unidades",
                "Produto|Código|Unidades|Receita",
                product,
                2 if j in (5, 6) else 0,
                1 if j == 4 else 3,
                [[2, 1, 0, 3, 4]] if j == 5 else None,
                tag="Até 50 produtos",
            )
            if j != 6
            else tb(
                "Ranking por receita",
                "Produto|Código|Unidades|Receita",
                [product[k] for k in (2, 1, 0, 3, 4)],
                0,
                3,
            )
        )
    if i == 6:
        if j == 9:
            return week()
        if j in (7, 8):
            if j == 7 and t < 2.6:
                return fm(
                    "Produtos comprados juntos",
                    [("Período", "01 a 07/06")],
                    "Consultar pares",
                    -1,
                    2.1,
                )
            return tb(
                "Produtos comprados juntos",
                "Produto|Comprado com|Pedidos",
                [["Protetor solar", "Creme hidratante", "14"]],
                0,
                2,
            )
        if j in (0, 2):
            return chart(
                "Receita por classe",
                [
                    ("Classe A", 7200, "R$ 7.200"),
                    ("Classe B", 1200, "R$ 1.200"),
                    ("Classe C", 600, "R$ 600"),
                ],
                t,
            )
        if j == 3:
            return percent(
                "Participação da classe A",
                0.8,
                [
                    ("Receita da classe A", "R$ 7.200"),
                    ("Receita dos produtos", "R$ 9.000"),
                ],
                t,
            )
        return tb(
            "Classificação de produtos",
            "Produto|Receita|Acumulado|Classe",
            [
                ["Protetor solar", "R$ 4.500", "50%", "A"],
                ["Creme hidratante", "R$ 2.700", "80%", "A"],
                ["Sabonete líquido", "R$ 600", "86,7%", "B"],
            ],
            0 if j == 4 else [0, 1],
            2,
        )
    if i == 7:
        if j in (0, 2):
            return cs(
                "Anúncios", ("Investimento", "R$ 200"), ("Receita atribuída", "R$ 600")
            )
        if j == 3:
            return cs(
                "Conversas e pedidos",
                ("Conversas iniciadas", "40"),
                ("Pedidos atribuídos", "4"),
            )
        if j == 4:
            return ca(
                "Custo por pedido",
                "R$ 200",
                "÷",
                "4",
                "R$ 50",
                "Investimento dividido pelos pedidos atribuídos",
            )
        if j == 5:
            return ca(
                "Retorno sobre o investimento",
                "R$ 600",
                "÷",
                "R$ 200",
                "3 vezes",
                "Cada real investido trouxe três reais em vendas.",
            )
        if j == 6:
            return ca(
                "Custo por novo cliente",
                "R$ 200",
                "÷",
                "1",
                "R$ 200",
                "Uma pessoa comprou pela primeira vez.",
            )
        if j == 8:
            return cs(
                "Antes de rever o orçamento",
                ("Investimento", "Em análise"),
                ("Próximo passo", "Aguarde a atualização"),
            )
        return tb(
            "Resultados por anúncio",
            "Campanha|ID do anúncio|Pedidos|Receita",
            [["Verão na Cidade", "789", "4", "R$ 600"]],
            0,
            1,
        )
    if i == 8:
        if j in (2, 3, 8) or (j == 4 and t < 2.25):
            return fm(
                "Pedidos dos Anúncios",
                [
                    ("Buscar por", "Campanha" if j == 2 else "Anúncio"),
                    ("ID da Meta", "789" if j != 2 else ""),
                ],
                "Buscar pedidos",
                1 if j == 3 else -1,
                1.85 if j == 4 else 3.5,
                "Confira a seleção e as datas." if j == 8 else "",
                ["Campanha", "Grupo", "Anúncio"] if j == 2 else None,
            )
        if j == 6:
            return ca(
                "Receita atribuída",
                "4",
                "×",
                "R$ 150",
                "R$ 600",
                "Confira o mesmo total na página Anúncios.",
            )
        if j == 7:
            return cs(
                "Confira o total antes de somar",
                ("Pedidos atribuídos", "R$ 600"),
                ("Em Vendas", "Confira o vínculo"),
            )
        return tb(
            "Pedidos atribuídos",
            "Anúncio|Conversa|Compra|Valor",
            [
                ["789", a, b, "R$ 150"]
                for a, b in [
                    ("01/06", "02/06"),
                    ("02/06", "04/06"),
                    ("03/06", "04/06"),
                    ("04/06", "05/06"),
                ]
            ],
            0,
            2 if j == 5 else 3,
            tag="Verão na Cidade",
        )
    if i == 9:
        if j in (0, 2, 3, 4):
            return chart(
                "Desfecho das conversas",
                [
                    ("Assistente virtual", 90, "90"),
                    ("Equipe", 60, "60"),
                    ("Sem desfecho", 10, "10"),
                ],
                t,
                2 if j == 3 else 0,
            )
        if j == 5:
            return cs(
                "Atendimentos humanos",
                ("Encerrados", "60"),
                ("Primeira resposta", "1 min 15 s"),
            )
        if j == 6:
            return cs(
                "Tempos de resposta",
                ("Primeira resposta", "1 min 15 s"),
                ("Tempo médio de resposta", "45 s"),
            )
        if j == 7:
            return cs(
                "Tempo médio",
                ("Espera na fila", "2 min"),
                ("Duração do atendimento", "12 min"),
            )
        return cs(
            "Quando falta informação",
            ("Tempo indisponível", "Sem registro"),
            ("Confira os atendimentos", "Encerrados"),
        )
    if i == 10:
        if j in (0, 2, 3):
            return cs(
                "Avaliações",
                ("Respostas", "30"),
                ("Nota média", "4,43 de 5"),
                ("Satisfação", "86,7%"),
                active=1 if j == 3 else 0,
            )
        if j == 4:
            return chart(
                "Distribuição por estrelas",
                [
                    (f"{5 - k} estrelas" if k != 4 else "1 estrela", v, str(v))
                    for k, v in enumerate([20, 6, 2, 1, 1])
                ],
                t,
            )
        if j == 5:
            return percent(
                "Satisfação dos clientes",
                26 / 30,
                [
                    ("Notas 4 e 5", "20 + 6 = 26"),
                    ("Total de respostas", "30 avaliações"),
                ],
                t,
            )
        if j == 6 and t < 3.8:
            return fm(
                "CSAT por atendente",
                [("Pesquisar atendente", "Azul")],
                "Limpar pesquisa",
                0,
                4,
            )
        if j == 8:
            return cs(
                "Tabela vazia",
                ("Confira o período", "01 a 07/06"),
                ("Respostas", "Verifique a atualização"),
            )
        return tb(
            "CSAT por atendente",
            "Atendente|Avaliações|Positivas|Satisfação",
            [["Equipe Azul", "20", "18", "90%"]]
            + ([["Equipe Verde", "10", "8", "80%"]] if j == 7 else []),
            0,
            1,
        )
    if i == 11:
        if j == 1:
            return cs(
                "Histórico publicado",
                ("Base de clientes", "Todo o histórico"),
                ("Meus clientes", "Período escolhido"),
            )
        if j in (0, 2, 3):
            return cs(
                "Base de clientes",
                ("Contatos cadastrados", "120"),
                ("Com compra", "80"),
                ("Sem compra identificada", "40"),
                active=2 if j == 3 else 0,
            )
        if j == 4:
            return ca(
                "Gasto médio por cliente",
                "R$ 9.500",
                "÷",
                "80",
                "R$ 118,75",
                "Valor médio no histórico disponível",
            )
        if j in (5, 8):
            return fm(
                "Base de clientes",
                [("Nome do cliente", "Cliente 01" if j == 5 else "Clie")],
                "Pesquisar",
                0,
                3,
                (
                    "Confira o nome e o segmento."
                    if j == 8
                    else "Cliente 01     •     2 pedidos     •     R$ 190"
                ),
            )
        if j == 7:
            return fm(
                "Cidades com mais contatos",
                [("Buscar cidade", "Belém")],
                "Pesquisar",
                0,
                3,
                "Belém     •     120 contatos",
            )
        return tb(
            "Histórico por cliente",
            "Cliente|Contatos|Pedidos|Receita|Última compra",
            [["Cliente 01", "1", "2", "R$ 190", "05/06"]],
            0,
            4,
        )


def scene(i, lesson, j, t, d):
    c.save()
    c.clipRect(sk.Rect.MakeXYWH(0, 185, 1920, 786))
    # Repaint text in device pixels for every camera move.
    k = j % 4
    factor = [0.025, 0.048, 0.034, 0][k]
    z = 1 + factor * e((t - 0.65) / 1.35) * e((d - t) / 0.95)
    c.translate(960, 559)
    c.scale(z, z)
    c.translate(-960, -559)
    targets = demo(i, j, t, d, lesson)
    if targets:
        p, age = move(targets, t)
        arrow(*p, age)
    c.restore()


def compose(i, lesson, t, times):
    j = max(0, sum(t >= a for a in times) - 1)
    st = times[j]
    d = times[j + 1] - st
    age = t - st
    if t < 1.8:
        intro(i, lesson, t)
        return
    header(lesson, j, len(times) - 1, age / d, t)
    if age > 0.69:
        scene(i, lesson, j, age, d)
        return
    q = e(age / 0.65)
    c.save()
    if j == 0:
        scene(i, lesson, j, age, d)
        c.save()
        c.translate(0, -1080 * ease(age / 0.75))
        intro(i, lesson, 2)
        box(0, 1064, 1920, 16, 0, mint)
        c.restore()
        c.restore()
        return
    c.clipRect(sk.Rect.MakeXYWH(0, 185, 1920, 786))

    def prev():
        span = times[j] - times[j - 1]
        scene(i, lesson, j - 1, span - 0.03, span)

    def new():
        scene(i, lesson, j, age, d)

    style = (j * 3 + i) % 7
    if j == len(times) - 2:
        style = 1
    if style == 0:
        prev()
        x = 1920 * (1 - q)
        c.save()
        c.translate(x, 0)
        box(0, 185, 1920, 800, 0, bg)
        box(0, 185, 9, 800, 0, blue)
        new()
        c.restore()
    elif style == 1:
        prev()
        p = sk.Path()
        p.addCircle(1610 if j % 2 else 622, 303, 1900 * q)
        c.clipPath(p, doAntiAlias=True)
        box(0, 185, 1920, 790, 0, bg)
        new()
    elif style == 2:
        prev()
        p = sk.Path()
        for n in range(4):
            frac = e((age - 0.06 * n) / 0.425)
            p.addRect(sk.Rect.MakeXYWH(0, 185 + n * 197, 1920 * frac, 198))
        c.clipPath(p)
        box(0, 185, 1920, 790, 0, bg)
        new()
    elif style == 3:
        c.save()
        c.translate(0, -q * 787)
        prev()
        c.restore()
        c.save()
        c.translate(0, (1 - q) * 787)
        new()
        c.restore()
    elif style == 4:
        if q < 0.5:
            prev()
        else:
            new()
        for k, col in enumerate([mint, blue, navy]):
            z = e((age - 0.045 * k) / 0.55)
            x = 4380 * z - 2350
            poly([(x, 185), (x + 2130, 185), (x + 2350, 973), (x + 220, 973)], col)
    elif style == 5:
        prev()
        w = q * 1920
        c.save()
        c.clipRect(sk.Rect.MakeXYWH(960 - w * 0.5, 185, w, 786))
        box(0, 185, 1920, 786, 0, bg)
        new()
        c.restore()
        if 0 < q < 1:
            for x in [960 - w * 0.5, 960 + w * 0.5]:
                stroke(x, 185, x, 971, blue, 5)
    else:
        c.save()
        c.translate(960, 575)
        s = 0.93 + 0.07 * abs(2 * q - 1)
        c.scale(s, s)
        c.translate(-960, -575)
        if q < 0.5:
            prev()
        else:
            new()
        c.restore()
        c.drawRect(
            sk.Rect.MakeXYWH(0, 185, 1920, 786),
            sk.Paint(
                Color=sk.ColorSetARGB(int((1 - abs(2 * q - 1)) * 255), 242, 246, 252)
            ),
        )
    c.restore()


def run(i):
    id = f"{i:02}"
    lesson = catalog[i - 1]
    if (
        len(lesson["segments"]) != (11 if i <= 6 else 10)
        or lesson["id"] != id
        or lesson["segments"][0]["at"] != 1.8
    ):
        raise ValueError("Revise a sequência de cenas e os tempos da aula " + id)
    src = "public/assets/academy-v1/" + id + ".mp4"
    duration = float(
        sp.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "a:0",
                "-show_entries",
                "stream=duration",
                "-of",
                "csv=p=0",
                src,
            ]
        )
    )
    times = [s["at"] for s in lesson["segments"]] + [duration]
    if "check" in sys.argv:
        for j in range(len(times) - 1):
            for t in [0.2, 1.9, 4.25]:
                compose(i, lesson, times[j] + t, times)
            from PIL import Image

            Image.fromarray(buf[:, :, [2, 1, 0]]).resize((400, 225)).save(
                f"fhd/{id}-{j}.jpg", quality=92
            )
        return
    proc = sp.Popen(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgra",
            "-s",
            "1920x1080",
            "-r",
            "25",
            "-i",
            "pipe:0",
            "-i",
            src,
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c:v",
            "libx264",
            "-threads",
            "3",
            "-preset",
            "veryfast",
            "-crf",
            "15",
            "-tune",
            "animation",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
            "fhd/" + id + ".mp4",
        ],
        stdin=sp.PIPE,
    )
    for k in range(round(duration * F)):
        compose(i, lesson, k / F, times)
        proc.stdin.write(memoryview(buf).cast("B"))
    proc.stdin.close()
    assert proc.wait() == 0
    print("OK", id, flush=True)


if __name__ == "__main__":
    catalog = json.loads(
        Path("src/academy-lessons.ts")
        .read_text(encoding="utf-8")
        .split(" = ", 1)[1]
        .strip()
        .removesuffix(";")
    )
    ids = [arg for arg in sys.argv[1:] if arg != "check"]
    if not ids or any(not n.isnumeric() or not 1 <= int(n) <= 11 for n in ids):
        sys.exit("Uso: python3 tools/render_academy.py [check] 1 2 ... 11")
    Path("fhd").mkdir(exist_ok=True)
    for arg in ids:
        run(int(arg))
