"""Política opcional da fila FARMA em memória. Nunca invoca a origem."""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta

from nexoflow_hub.history_queue import HistoryQueue, process


def simular(reservar, menos_tentativas=24):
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
                (5 + int(i < -menos_tentativas) * 20, base.timestamp() + i * 60, janela),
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
    assert (antes, depois) == ((119, 12), (124, 12))
    # Mesmos 129 períodos e prazos. Só muda quantos tiveram cinco tentativas.
    antes, depois = simular(False, 105), simular(True, 105)
    print("Com 105 posições menos tentadas", antes, depois)
    assert (antes, depois) == ((105, 12), (129, 12))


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


def test_geracao_superada_nao_gasta_as_oito_vagas():
    with closing(sqlite3.connect(":memory:")) as db:
        fila = HistoryQueue(db)
        inicio, fim = "2026-12-01T01:00:00", "2026-12-01T02:00:00"
        fila._new(inicio, fim, 1, 1)
        nova = fila._new(inicio, fim, 2, 1)
        db.execute("UPDATE fila_paginas SET retomar=300 WHERE janela=?", (nova,))
        db.commit()
        for reserva in (False, True):
            s = process(fila, lambda *a: (500, None), clock=lambda: 100, reservar_antigas=reserva)
            assert s["consultas_rodada"] == 0
            assert s["estado"] == "parcial" and not s["cobertura_comercial_confirmada"]
        assert fila.due(300)[0] == nova


def test_adiamento_durante_http_sem_mudar_contador():
    with closing(sqlite3.connect(":memory:")) as db:
        fila = HistoryQueue(db)
        fila._new("2026-12-01T01:00:00", "2026-12-01T02:00:00", 1, 10)
        db.commit()

        def ler(*args):
            with db:
                db.execute("UPDATE fila_paginas SET retomar=7200")
            return 500, None

        s = process(fila, ler, clock=lambda: 100, reservar_antigas=True)
        assert s["respostas_superadas"] == 1
        assert s["janelas"] == {"pendente": 1}
        assert fila.due(7199) is None
        assert fila.due(7200)[8] == 0


def test_retry_after_sobrevive_a_reabertura(tmp_path, monkeypatch):
    import pytest
    from nexoflow_hub import transfer_reconciliation as servico
    from nexoflow_hub.real_read_transport import ProbePending

    monkeypatch.setattr(servico, "STATE", tmp_path)
    with pytest.raises(ProbePending, match="FARMALIDER_RETRY_AFTER"):
        servico.farm_cooldown("3600")
    path = tmp_path / "fila.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        fila = HistoryQueue(db)
        with db:
            fila._new("2026-12-01T01:00:00", "2026-12-01T02:00:00", 1, 1)
    chamadas = []

    def ler(*args):
        servico.farm_cooldown()
        chamadas.append(1)
        return 200, None

    with closing(sqlite3.connect(path)) as db:
        s = process(HistoryQueue(db), ler, reservar_antigas=True)
        assert not chamadas and s["pendencias"] == {"RETRY_AFTER": 1}
        assert not s["publicado"] and not s["cobertura_comercial_confirmada"]
