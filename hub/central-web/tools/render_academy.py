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


schema = json.loads(
    Path(__file__).with_name("academy-metricas.json").read_text(encoding="utf-8")
)


def header(lesson, j, n, at, t):
    c.clear(color(bg))
    box(0, 0, W, 91, 0, white)
    text(67, 45, "NexoFlow", 37, ink, 1)
    text(261, 45, "Métricas", 37, ink)
    text(482, 46, "Delivery", 27, muted)
    text(900, 46, "DADOS SIMULADOS", 22, teal, 1)
    text(1310, 46, "Ambiente", 23, muted)
    text(1446, 46, "Homologação", 24, ink, 1)
    box(1669, 15, 176, 61, 14, pale)
    text(1757, 45, "?   Ajuda", 26, blue, 1, 150, 0.5)
    box(0, 91, W, 93, 0, white)
    active = 1 if lesson["id"] == "01" and j == 7 else int(lesson["id"]) - 1
    labels = [p["title"] for p in catalog]
    widths = [font(20, 0).measureText(a) for a in labels]
    gap = (1810 - sum(widths)) / 10
    x = 55
    for k, (name, w) in enumerate(zip(labels, widths, strict=True)):
        text(x, 137, name, 20, blue if k == active else muted, int(k == active), w + 5)
        if k == active:
            box(x - 5, 179, w + 12, 5, 2, blue)
        x += w + gap
    box(0, 973, W, 107, 0, navy)
    text(78, 1024, "ACADEMY", 24, mint, 1)
    text(272, 1024, lesson["title"], 28, white, 1, 570)
    for a in range(n):
        x = 1010 + 65 * a
        box(x, 1020, 54, 8, 4, "325174")
        if a <= j:
            box(x, 1020, 54 * (1 if a < j else at), 8, 4, mint)
    text(1844, 1024, f"{j + 1:02} / {n}", 25, white, 1, 120, 1)


def label(x, y, s, sz, w, co=ink, bold=0):
    words = s.split()
    if font(sz, bold).measureText(s) <= w or len(words) == 1:
        text(x, y, s, sz, co, bold, w)
        return
    cut = min(
        range(1, len(words)),
        key=lambda k: max(
            font(sz, bold).measureText(" ".join(row)) for row in (words[:k], words[k:])
        ),
    )
    for i, row in enumerate((words[:cut], words[cut:])):
        text(x, y + (i - 0.5) * sz * 1.15, " ".join(row), sz, co, bold, w)


def titlebar(i):
    box(83, 227, 175, 43, 9, pale)
    text(98, 248, "FarmaLíder", 24, blue, 1, 156)
    text(84, 321, catalog[i - 1]["title"], 52, ink, 1, 794)
    text(952, 320, "Segmento", 26, muted)
    bubble(1106, 287, "FarmaLíder", False, 224)
    bubble(1356, 287, "Imprimir", False, 190)
    bubble(1569, 287, "Exportar PDF", True, 265)


def field(x, y, w, name, value, active=False, dropdown=False):
    text(x, y, name, 26, muted, 0, w)
    box(x, y + 32, w, 78, 12, white)
    box(x, y + 32, w, 78, 12, blue if active else "8494a9", 3 if active else 2)
    text(x + 19, y + 71, value, 29, ink, 0, w - (72 if dropdown else 38))
    if dropdown:
        stroke(x + w - 43, y + 68, x + w - 32, y + 79, muted)
        stroke(x + w - 32, y + 79, x + w - 21, y + 68, muted)


def period(i, t, j):
    titlebar(i)
    box(84, 417, 1752, 277, 25, white)
    box(84, 417, 1752, 277, 25, line, 2)
    offset = i in (3, 6) and j == 9
    start, end = (
        ("08/06/2026", "14/06/2026") if offset else ("01/06/2026", "07/06/2026")
    )
    field(148, 506, 349, "Período", "Personalizado", False, True)
    field(539, 506, 341, "Início", start, t < 1.63)
    field(919, 506, 341, "Fim", end, 1.63 <= t < 3)
    bubble(1325, 545, "Aplicar período", not 3.11 < t < 3.29, 378)
    if t > 3.2:
        text(
            87,
            765,
            start
            + " a "
            + end
            + " · "
            + ("Fuso da conta de anúncios" if i in (7, 8) else "Belém"),
            30,
            muted,
        )
    return [
        (0.55, (1234, 333)),
        (1.31, (836, 582)),
        (2.08, (1212, 580)),
        (3.12, (1594, 595)),
    ]


def metrics(i, t, highlight, subset=None, pending=False):
    values = {
        1: ["R$ 9.500,00", "100", "R$ 9.000,00", "R$ 95,00"],
        2: ["R$ 9.500,00", "100", "R$ 9.000,00", "R$ 500,00"],
        3: ["80", "100", "R$ 9.500,00", "R$ 118,75", "1,25", "25,00%"],
        4: ["80", "100", "R$ 9.500,00"],
        5: ["R$ 9.000,00", "231", "6"],
        6: ["R$ 9.000,00", "6", "231", "2", "2", "2", "98,33%"],
        7: ["R$ 200,00", "4", "R$ 600,00", "40", "R$ 50,00", "3×", "R$ 200,00"],
        9: [
            "160",
            "90",
            "60",
            "10",
            "60",
            "1 min 15 s",
            "45 s",
            "12 min 00 s",
            "2 min 00 s",
        ],
        10: ["30", "4,43 de 5", "86,7%"],
        11: ["120", "80", "40", "0", "R$ 9.500,00", "R$ 118,75"],
    }
    names = schema["kpis"][i - 1]
    fields = list(range(len(names))) if subset is None else list(subset)
    if pending:
        for k in fields:
            values[i][k] = "Em análise" if i == 7 else "Aguardando coleta"
    titlebar(i)
    cols = min(len(fields), 3 if len(fields) in (5, 6) else 4)
    w = (1750 - 24 * (cols - 1)) / cols
    h = 218 if len(fields) > cols else 292
    targets = []
    for k, n in enumerate(fields):
        x = 85 + (w + 24) * (k % cols)
        y = (
            (398 if h == 218 else 455)
            + (h + 22) * (k // cols)
            + 37 * (1 - ease((t - 0.09 * k) / 0.62))
        )
        selected = n in highlight and t > 0.4 + highlight.index(n) * 1.79
        box(x, y, w, h, 21, white)
        box(x, y, w, h, 21, blue if selected else line, 4 if selected else 2)
        box(x + 24, y + 20, 46, 46, 11, pale)
        for m, v in enumerate([14, 23, 17]):
            box(x + 35 + m * 10, y + 55 - v, 5, v, 2, blue)
        label(x + 24, y + h * 0.46, names[n], 28 if h == 218 else 31, w - 45, muted)
        text(x + 24, y + h * 0.76, values[i][n], 44 if h == 218 else 59, ink, 1, w - 55)
        if n in highlight:
            targets.append((1.12 + highlight.index(n) * 1.79, (x + w - 78, y + 65)))
    if i == 3:
        text(87, 899, "20 de 80 clientes já tinham comprado antes.", 28, muted)
    if i == 7:
        text(88, 899, "Ver detalhes", 26, blue, 1)
        if not pending:
            text(323, 899, "CAC do período  ·  4 pedidos de 1 comprador", 26, muted)
    return sorted(targets)


def frame(title, tag=""):
    box(74, 232, 1772, 674, 29, white)
    box(74, 232, 1772, 674, 29, line, 2)
    text(132, 299, title, 43, ink, 1, 1210)
    if tag:
        text(1784, 300, tag, 27, teal, 1, 420, 1)


def calc(title, a, op, b, answer, explain, t, span):
    frame(title, "CÁLCULO DA AULA")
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
    for a, (name, val, display) in enumerate(rows):
        step = 448 / len(rows)
        y = 386 + (a + 0.5) * step
        label(
            138, y, name, 32, 428, ink, int(a == mark)
        ) if title == "Desfecho das conversas" else text(
            138, y, name, 34, ink, 1 if a == mark else 0, 428
        )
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


def money(v):
    return currency(v) + ",00"


def report(
    key,
    t,
    rows,
    selected=0,
    sort=None,
    query=None,
    widths=None,
    focus_rows=(0,),
    empty=False,
):
    spec = schema["tables"][key]
    cols = spec["columns"]
    if not all(len(row) == len(cols) for row in rows):
        raise ValueError(key)
    widths = widths or [1] * len(cols)
    if len(widths) != len(cols):
        raise ValueError(key)
    size = [1668 * v / sum(widths) for v in widths]
    left = [126 + sum(size[:k]) for k in range(len(cols))]
    frame(spec["title"], "XLSX" if key == "xlsx" else "")
    top = 364
    controls = []
    if query:
        name, value, action = query
        typing = value[: int(len(value) * ramp((t - 0.45) / 1.43))]
        field(137, 380, 695, name, typing, t < 2.32)
        if key == "cidade":
            field(880, 380, 484, "Cidade", "Todas", False, True)
        elif action:
            bubble(885, 415, action, action == "Pesquisar", 313)
        elif typing:
            text(779, 450, "×", 36, blue, 1)
        controls = (
            [(0.65, (633, 457)), (2.45, (1026, 471))]
            if action
            else [(0.86, (623, 468))]
        )
        top = 519
    if key == "pares" and t < 2.55:
        bubble(1412, 267, "Consultar pares", True, 356)
        controls = [(2.1, (1588, 319))]
        rows = []
    box(117, top, 1686, 90, 10, "edf2f9")
    active = selected
    y0 = top + 90
    step = min(
        86,
        (822 - y0 if key in ("base", "pedidos", "cidade", "clientes") else 881 - y0)
        / max(len(rows), 1),
    )
    if sort:
        for ts, index, _order in sort:
            if t > ts:
                active = index
    sortable = {
        "vendas": [0, 1, 2, 3, 4],
        "destaque": [1, 2],
        "clientes": [1, 2, 3, 4],
        "pedidos": [1, 3, 4, 5],
        "ranking": [2, 3],
        "abc": [2, 3],
        "pares": [2],
        "ads": [2, 3, 4, 5],
        "csat": [1, 2, 3, 4],
        "base": [1, 3, 4, 5],
        "cidade": [0, 1],
        "idade": [1],
        "canais": [1],
    }.get(key, [])
    sorted_by = sortable[0] if sortable else None
    if sort:
        for ts, index, _order in sort:
            if t >= ts:
                sorted_by = index
    for k, name in enumerate(cols):
        col = blue if active == k else muted
        label(
            left[k] + 9,
            top + 43,
            name,
            27,
            size[k] - (50 if k in sortable else 21),
            col,
            1,
        )
        if k in sortable:
            text(
                left[k] + size[k] - 28,
                top + 43,
                "↓" if sorted_by == k else "↕",
                24,
                col,
                1,
            )
        if k == active:
            box(
                left[k] + 8,
                top + 83,
                min(size[k] - 15, 177) * ease(t / 0.45),
                5,
                2,
                blue,
            )
    for a, row in enumerate(rows):
        pos = a
        if sort:
            for ts, _index, order in sort:
                pos = mix(pos, order.index(a), e((t - ts) / 0.7))
        y = y0 + pos * step
        marked = a in focus_rows
        box(117, y, 1686, step - 1, 6, pale if marked else white)
        for k, v in enumerate(row):
            label(
                left[k] + 9,
                y + step * 0.5,
                str(v),
                27 if len(cols) > 4 else 29,
                size[k] - 20,
                blue if k == active and marked else ink,
                int(marked),
            )
        stroke(117, y + step - 1, 1803, y + step - 1, line, 1)
    if key in ("base", "pedidos", "cidade", "clientes"):
        text(145, 858, "Anterior", 24, muted)
        text(317, 858, "Próxima", 24, blue, 1)
    if empty:
        text(133, 736, "Nenhuma avaliação no período.", 30, muted)
    if key == "ranking":
        if sort and sort[0][0] > 0:
            return [
                (ts, (left[index] + size[index] - 48, top + 62))
                for ts, index, order in sort
            ]
        if query[1]:
            return [(0.8, (610, 449)), (5.18, (778, 455))]
        controls = []
    if controls:
        return controls
    if sort and sort[0][0] > 0:
        return [
            (ts, (left[index] + size[index] - 48, top + 62))
            for ts, index, order in sort
        ]
    return [(1.6, (left[selected] + size[selected] - 37, top + 71))]


def help_panel(lesson, t):
    frame(lesson["title"])
    box(136, 426, 813, 244, 19, pale)
    text(179, 491, "Dúvidas sobre o relatório?", 38, ink, 1)
    text(179, 579, "Abra a Ajuda para consultar o Manual.", 32, muted)
    q = e((t - 0.78) / 0.54)
    x = 1920 - 916 * q
    box(x, 185, 916, 785, 0, white)
    stroke(x, 185, x, 968, line)
    text(x + 50, 244, "NEXOFLOW MÉTRICAS", 22, blue, 1)
    text(x + 50, 310, "Como podemos ajudar?", 39, ink, 1)
    text(x + 50, 373, "Você está em " + lesson["title"] + ".", 28, muted, 0, 795)
    for k, (name, description) in enumerate(
        [
            (
                "Manual do NexoFlow",
                "Aprenda a usar os filtros, entender os indicadores e resolver dúvidas.",
            ),
            (
                "Academy",
                "Veja a demonstração de "
                + lesson["title"]
                + " ou escolha outra das 11 aulas.",
            ),
            ("Problemas comuns", "Carregamento, dados parciais, permissões e PDF."),
        ]
    ):
        y = 433 + k * 151
        box(x + 49, y, 818, 135, 15, pale if not k else bg)
        text(x + 81, y + 36, name, 30, blue if not k else ink, 1)
        label(x + 81, y + 87, description, 23, 738, muted)
    return [(0.75, (1752, 58)), (2.25, (1565, 488))]


products = [
    ["Sabonete líquido", "001", 60, money(600)],
    ["Creme hidratante", "002", 54, money(2700)],
    ["Protetor solar", "003", 45, money(4500)],
    ["Shampoo suave", "004", 30, money(600)],
    ["Escova dental", "005", 27, money(450)],
    ["Algodão", "006", 15, money(150)],
]
orders = [10, 14, 12, 18, 16, 20, 10]
revenue = [950, 1390, 1340, 1600, 1790, 1580, 850]
sales = [
    [f"0{k + 1}/06/2026", q, money(a - q * 5), money(q * 5), money(a)]
    for k, (q, a) in enumerate(zip(orders, revenue, strict=True))
][::-1]


def ad_search(t, j):
    frame("Pedidos dos Anúncios")
    field(
        135,
        419,
        535,
        "Buscar por",
        "Campanha" if j == 2 and t < 3.6 else "Anúncio",
        j == 2,
        True,
    )
    field(
        726,
        419,
        537,
        "ID na Meta",
        ""
        if j == 2
        else "789"[: int(3 * ramp((t - 0.85) / 1.63))]
        if j == 3
        else "789",
        j == 3,
    )
    bubble(1324, 457, "Buscar pedidos", True, 422)
    if j == 2 and 0.74 < t < 3.6:
        box(135, 531, 535, 250, 12, white)
        box(135, 531, 535, 250, 12, line, 2)
        for n, name in enumerate(["Campanha", "Grupo de anúncios", "Anúncio"]):
            if n == min(2, int((t - 0.74) * 1.07)):
                box(144, 539 + n * 78, 519, 78, 7, pale)
            text(172, 578 + n * 78, name, 29, ink)
    else:
        text(
            137,
            655,
            "Selecione um ID na Meta para consultar os pedidos atribuídos.",
            32,
            muted,
        )
    if j == 2:
        return [(0.7, (609, 497)), (3.54, (506, 753))]
    if j == 3:
        return [(0.66, (887, 500))]
    return [(1.55, (1533, 502))]


def demo(i, j, t, d, lesson):
    def calc_example(title, a, op, b, v, desc):
        return calc(title, a, op, b, v, desc, t, d)

    def cards(*highlight, subset=None, pending=False):
        return metrics(i, t, highlight, subset, pending)

    if j == len(lesson["segments"]) - 1:
        if i == 8 and t < 3.7:
            frame("Pedidos dos Anúncios")
            field(135, 419, 535, "Buscar por", "Campanha", False, True)
            field(726, 419, 537, "ID na Meta", "123", True)
            bubble(1324, 457, "Buscar pedidos", True, 422)
            return [(2.7, (1560, 505))]
        if i == 10 and t < 3.22:
            return report(
                "xlsx",
                t,
                [
                    [
                        "07/06/2026",
                        "10:15:00",
                        "Cliente 01",
                        "5",
                        "Atendimento rápido.",
                    ],
                    ["06/06/2026", "15:30:00", "Cliente 02", "4", "Pedido entregue."],
                ],
                4,
                widths=[1, 1, 1, 0.55, 1.8],
            )
        return help_panel(lesson, t - {8: 3.7, 10: 3.22}.get(i, 0))
    if (
        (i == 1 and j in [1, 2])
        or (i not in [1, 11] and j == 1)
        or i in (3, 6)
        and j == 9
    ):
        return period(i, t, j)
    if i in (1, 2):
        if (i, j) in [(1, 3), (2, 2)]:
            return cards(0, 1)
        if j == 4 or (i == 2 and j == 6):
            return calc_example(
                "Ticket médio",
                "R$ 9.500",
                "÷",
                "100",
                "R$ 95",
                "Faturamento da semana dividido pelos pedidos válidos",
            )
        if (i, j) in [(1, 6), (2, 7)]:
            return cards(0, 1, 2, 3)
        if i == 1 and j != 7:
            if j == 5 and t < 2.1:
                return report(
                    "resumo",
                    t,
                    [[a, "Aberto", b] for a, _, _, _, b in sales],
                    2,
                    focus_rows=(2,),
                )
            return linechart(t - 2.1 if j == 5 else t, j == 9)
        if i == 2 and j == 3:
            if t < 3.12:
                return cards(2, 3)
            return calc(
                "Composição do faturamento",
                "R$ 9.000",
                "+",
                "R$ 500",
                "R$ 9.500",
                "Receita de produtos + frete",
                t - 3.12,
                d - 3.12,
            )
        return report(
            "vendas",
            t,
            sales,
            2 if j == 5 else 4,
            [(1.2, 4, [2, 3, 1, 5, 4, 6, 0]), (5.3, 1, [1, 3, 2, 5, 4, 0, 6])]
            if j == 9
            else None,
            focus_rows=(2, 1) if j == 9 else (2,),
        )
    if i == 3:
        if j in [0, 2]:
            return cards(0, 1)
        if j == 3:
            return calc_example(
                "Pedidos por cliente",
                "100",
                "÷",
                "80",
                "1,25",
                "Pedidos divididos pelo número de compradores",
            )
        if j == 4:
            return calc_example(
                "Receita média por cliente",
                "R$ 9.500",
                "÷",
                "80",
                "R$ 118,75",
                "O valor considera todas as compras de cada pessoa.",
            )
        if j == 5:
            return calc_example(
                "Por pedido ou por cliente?",
                "R$ 95",
                "×",
                "1,25",
                "R$ 118,75",
                "Ticket médio × pedidos por cliente",
            )
        if j == 6:
            return cards(5)
        rows = [
            ["Cliente 01", 2, money(190)],
            ["Cliente 03", 2, money(180)],
            ["Cliente 02", 1, money(260)],
        ]
        if j == 7:
            return report(
                "destaque", t, rows, 1, [(1.5, 1, [0, 1, 2]), (4.4, 2, [2, 0, 1])]
            )
        return report(
            "clientes",
            t,
            [
                r + [money(v), date + "/06/2026"]
                for r, v, date in zip(
                    rows, [95, 90, 260], ["05", "06", "03"], strict=True
                )
            ],
            4,
        )
    if i == 4:
        if j == 2:
            if t < 4:
                return cards(0, 1)
            return report(
                "destaque",
                t,
                [["Cliente 01", 2, money(190)], ["Cliente 02", 1, money(260)]],
                1,
            )
        if j == 9:
            return calc_example(
                "Compras do mesmo cliente",
                "R$ 95",
                "+",
                "R$ 95",
                "R$ 190",
                "Compare a soma com Meus clientes no mesmo período.",
            )
        rows = [
            ["Cliente 01", "05/06/2026", "100", "1 × Item A", 1, money(95)],
            ["Cliente 01", "05/06/2026", "101", "1 × Item B", 1, money(95)],
        ]
        query = None
        if j == 3:
            query = ("Nome do cliente", "Cliente 01", "Pesquisar")
        if j == 8:
            query = (
                "Nome do cliente",
                "Cliente 01" if t < 2.45 else "",
                "Limpar pesquisa" if t < 2.45 else "Pesquisar",
            )
        if j == 3 and t < 2.46 or j == 8 and t > 2.45:
            rows.append(
                ["Cliente 02", "03/06/2026", "102", "2 × Item C", 2, money(260)]
            )
        return report(
            "pedidos",
            t,
            rows,
            4 if j == 6 else 2 if j in [5, 7] else 5,
            query=query,
            widths=[1, 1.12, 1.14, 1.24, 0.92, 1],
            focus_rows=(0, 1),
        )
    if i == 5:
        if j == 2:
            return cards(0, 1, 2)
        if j in (0, 3):
            return chart(
                "5 mais vendidos por unidades",
                [(r[0], r[2], str(r[2])) for r in products[:5]],
                t,
            )
        filtering = j == 7 and 0.64 < t < 5.24
        data = [products[0]] if filtering else products
        if j in (5, 6):
            data = products
        if j == 6:
            data = [products[k] for k in (2, 1, 0, 3, 4, 5)]
        return report(
            "ranking",
            t,
            data,
            1 if j == 4 else 3,
            [(1.64, 3, [2, 1, 0, 3, 4, 5])]
            if j == 5
            else [(0, 3, list(range(6)))]
            if j == 6
            else None,
            query=("Buscar no ranking", "sabonete" if filtering else "", None),
            widths=[1.7, 0.82, 1, 1.1],
            focus_rows=(2,) if j == 5 else (0, 2) if j == 9 else (0,),
        )
    if i == 6:
        if j == 0:
            return cards(0, 3, 6)
        if j in (7, 8):
            return report(
                "pares",
                t if j == 7 else t + 3,
                [["Protetor solar", "Creme hidratante", 14]],
                2,
            )
        if j == 2:
            return chart(
                "Receita por classe",
                [
                    (a, b, money(b))
                    for a, b in [
                        ("Classe A", 7200),
                        ("Classe B", 1200),
                        ("Classe C", 600),
                    ]
                ],
                t,
            )
        if j == 3:
            return calc_example(
                "Participação da classe A",
                "R$ 7.200",
                "÷",
                "R$ 9.000",
                "80%",
                "Receita da classe A dividida pela receita de produtos",
            )
        return report(
            "abc",
            t,
            [
                [products[k][0], products[k][1], products[k][3], p, cl]
                for k, p, cl in zip(
                    [2, 1, 0, 3, 4, 5],
                    ["50,00%", "80,00%", "86,67%", "93,33%", "98,33%", "100,00%"],
                    "AABBCC",
                    strict=True,
                )
            ],
            3,
            widths=[1.3, 0.67, 1, 1.35, 0.65],
            focus_rows=(0,) if j == 4 else (0, 1),
        )
    if i == 7:
        if j in [0, 2]:
            return cards(0, 2)
        if j == 3:
            return cards(3, 1)
        if j == 4:
            return calc_example(
                "Custo por pedido (CPA)",
                "R$ 200",
                "÷",
                "4",
                "R$ 50",
                "Investimento dividido pelos pedidos confirmados",
            )
        if j == 5:
            return calc_example(
                "Retorno sobre anúncios (ROAS)",
                "R$ 600",
                "÷",
                "R$ 200",
                "3 vezes",
                "Cada real investido trouxe três reais em vendas.",
            )
        if j == 6:
            if t < 3.15:
                return cards(6)
            return calc(
                "CAC do período",
                "R$ 200",
                "÷",
                "1",
                "R$ 200",
                "4 pedidos da mesma pessoa. Ela conta uma vez no período.",
                t - 3.15,
                d - 3.15,
            )
        if j == 8:
            return cards(0, pending=True)
        return report(
            "ads",
            t,
            [["Verão na Cidade", "789", money(200), 40, 4, money(600)]],
            1,
            widths=[1.32, 1.28, 1.24, 0.94, 0.87, 1.04],
        )
    if i == 8:
        if j == 8 and t < 3.55:
            return period(i, t, j)
        if j in (2, 3, 8) or (j == 4 and t < 2.23):
            return ad_search(t, j)
        if j == 6:
            return calc_example(
                "Receita",
                "4",
                "×",
                "R$ 150",
                "R$ 600",
                "Confira o mesmo total em Receita confirmada, na página Anúncios.",
            )
        return report(
            "atribuicao",
            t,
            [
                [
                    "Verão na Cidade",
                    "789",
                    f"0{a}/06/2026",
                    f"0{b}/06/2026",
                    "Dentro do ciclo de 7 dias",
                    money(150),
                ]
                for a, b in [(4, 5), (3, 4), (2, 4), (1, 2)]
            ],
            3 if j == 5 else 4 if j == 7 else 5,
            widths=[1.15, 1.06, 1, 1, 1.27, 0.85],
        )
    if i == 9:
        if j in [0, 2]:
            return cards(0, 1, 2, subset=range(4))
        if j in [3, 4]:
            rows = [
                (name, val, str(val))
                for name, val in zip(schema["kpis"][8][1:4], [90, 60, 10], strict=True)
            ]
            chart("Desfecho das conversas", rows, t, 2 if j == 3 else 0)
            text(136, 864, "Conversas atualizadas em 07/06/2026, 18:00", 25, muted)
            return [(1.5, (1323, 751 if j == 3 else 445))]
        return cards(
            *{5: [4, 5], 6: [5, 6], 7: [8, 7], 8: [4]}[j],
            subset=range(4, 9),
            pending=j == 8,
        )
    if i == 10:
        if j in [0, 2, 3]:
            return cards(1, 2) if j == 3 else cards(0, 1)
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
            return calc_example(
                "CSAT da FarmaLíder · 4 e 5 estrelas",
                "26",
                "÷",
                "30",
                "86,7%",
                "Avaliações com quatro ou cinco estrelas sobre o total de respostas",
            )
        if j == 8 and t > 5.45:
            frame("Comentários das avaliações")
            bubble(134, 421, "Exportar comentários em XLSX", True, 546)
            return [(7.5, (583, 465))]
        rows = [["Azul", 20, 18, "90,0%", "4,60"], ["Verde", 10, 8, "80,0%", "4,10"]]
        typed = (j == 6 and t > 0.68) or (j == 7 and t < 1.7)
        if j == 8:
            rows = []
        return report(
            "csat",
            t,
            rows[:1] if typed else rows,
            1,
            query=("Pesquisar atendente", "Azul" if typed else "", None),
            empty=j == 8,
        )
    if i == 11:
        if j == 1 and 3 < t < 5.9:
            return report("canais", t - 3, [["WhatsApp", 120]], 1)
        if j == 1 and t >= 5.9:
            return report("idade", t - 5.9, [["Não informada", 120]], 1)
        if j in (0, 1, 2, 3):
            return cards(2) if j == 3 else cards(0, 1, 2)
        if j == 4:
            if t < 3:
                return cards(5)
            return calc(
                "LTV",
                "R$ 9.500",
                "÷",
                "80",
                "R$ 118,75",
                "Gasto médio por cliente em todo o histórico disponível",
                t - 3,
                d - 3,
            )
        if j == 7:
            if t < 2.48:
                return report(
                    "base",
                    t,
                    [["Cliente 01", 1, "Com compra", 2, money(190), "05/06/2026"]],
                    4,
                    query=("Nome do cliente", "Cliente 01", "Limpar pesquisa"),
                )
            return report(
                "cidade",
                t - 2.48,
                [["Belém/PA", 120]],
                1,
                query=("Buscar cidade", "Belém", None),
            )
        rows = [["Cliente 01", 1, "Com compra", 2, money(190), "05/06/2026"]]
        if (j == 5 and t < 2.45) or j == 8:
            rows.append(["Cliente 02", 1, "Com compra", 1, money(260), "03/06/2026"])
        return report(
            "base",
            t,
            rows,
            5 if j == 6 else 0,
            query=(
                "Nome do cliente",
                "Clie" if j == 8 else "Cliente 01",
                "Pesquisar" if j != 6 else "Limpar pesquisa",
            ),
            widths=[1.04, 0.9, 1.14, 0.87, 1.1, 1.1],
        )
    raise ValueError((i, j))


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
