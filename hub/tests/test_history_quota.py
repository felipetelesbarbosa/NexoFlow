"""Política opcional da fila FARMA em memória. Nunca invoca a origem."""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta

from nexoflow_hub.history_queue import HistoryQueue, process


def simular(reservar):
    base = datetime(2026, 12, 1, tzinfo=UTC)
    with closing(sqlite3.connect(":memory:")) as db:
        fila = HistoryQueue(db)

        def abrir(hora):
            inicio = (base + timedelta(hours=hora)).strftime("%Y-%m-%dT%H:%M:%S")
            fim = (base + timedelta(hours=hora + 1)).strftime("%Y-%m-%dT%H:%M:%S")
            return fila._new(inicio, fim, 1, 1)

        for i in range(-129, 0):
            janela = abrir(i)
            db.execute(
                "UPDATE fila_paginas SET tentativas=?,retomar=? WHERE janela=?",
                (5 + int(i < -24) * 20, base.timestamp() + i * 60, janela),
            )
        totais = []
        for rodada in range(24):
            if rodada % 2 == 0:
                abrir(rodada // 2)
            db.commit()
            agora = base.timestamp() + rodada * 1800

            def consulta(query, page, timeout):
                return 500, None

            resultado = process(
                fila, consulta, clock=lambda agora=agora: agora, reservar_antigas=reservar
            )
            assert resultado["consultas_rodada"] == 8
            totais.append(
                db.execute("""SELECT count(*) FILTER (WHERE janela<=129),
                count(*) FILTER (WHERE janela>129) FROM fila_paginas WHERE observado IS NOT NULL""").fetchone()
            )
        assert db.execute(
            "SELECT count(*) FROM fila_paginas WHERE estado='pendente'"
        ).fetchone() == (141,)
        return totais[-1]


def test_compara_24_rodadas():
    antes, depois = simular(False), simular(True)
    print("Posições antigas e recentes em 24 rodadas", antes, depois)
    assert depois[0] > antes[0] and depois[1] == antes[1] == 12


def test_reserva_respeita_429_prazo_e_orcamento():
    with closing(sqlite3.connect(":memory:")) as db:
        fila = HistoryQueue(db)
        for i in range(4):
            fila._new(f"2026-12-01T0{i}:00:00", f"2026-12-01T0{i + 1}:00:00", 1, 1)
        db.execute("UPDATE fila_paginas SET retomar=200,tentativas=7 WHERE janela=1")
        db.commit()
        r = process(
            fila, lambda *a: (429, None), clock=lambda: 100, reservar_antigas=True
        )
        assert r["consultas_rodada"] == 1
        r = process(
            fila,
            lambda *a: (500, None),
            clock=lambda: 100,
            max_requests=1,
            reservar_antigas=True,
        )
        assert r["consultas_rodada"] == 1
        assert db.execute(
            "SELECT tentativas FROM fila_paginas WHERE janela=1"
        ).fetchone() == (7,)
