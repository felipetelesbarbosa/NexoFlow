"""Fila FARMA: fixtures sintéticas; nenhum serviço ou segredo real."""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from nexoflow_hub.history_queue import HistoryQueue, process
from nexoflow_hub.real_read_transport import ProbePending

from order_history import HISTORY_EMPTY_MESSAGE, HistoryQuery, empty_history_envelope

NOW = datetime(2026, 11, 30, 18, 45, tzinfo=UTC)
A, B = "2026-11-30T12:00:00", "2026-11-30T13:00:00"


def order(i):
    return {
        "capa": {
            "id": i,
            "segmento": "FARMA",
            "codCliente": 1,
            "emissao": "2026-11-30T12:20:00-03:00",
            "status": 2,
            "formaPagamento": 3,
            "frete": "0.00",
        },
        "itens": [
            {
                "id": i,
                "codPedido": i,
                "codProduto": 15,
                "descricao": "Produto sintético",
                "quantidade": 1,
                "valor": "7.25",
                "total": "7.25",
                "desconto": 0,
            }
        ],
    }


def payload(q, p, total, ids):
    return {
        "pedidos": [order(i) for i in ids],
        "pagina": p,
        "limite": q.limit,
        "totalRegistros": total,
        "totalPaginas": (total + q.limit - 1) // q.limit,
    }


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "queue.sqlite3"
        self.db = sqlite3.connect(self.path)
        self.q = HistoryQueue(self.db)
        self.t = NOW.timestamp()

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def add(self, a=A, b=B, limit=1):
        with self.db:
            return self.q._new(a, b, 1, limit)

    def run_tick(self, reader, n=8):
        return process(
            self.q, reader, max_requests=n, clock=lambda: self.t, monotonic=lambda: 0
        )

    def test_outro_executor_concluiu_durante_http(self):
        for resposta in (200, 500):
            with self.subTest(resposta=resposta):
                self.add(limit=10)

                def read(q, p, t, resposta=resposta):
                    # Segundo acesso ao mesmo SQLite enquanto o primeiro espera a API.
                    with closing(sqlite3.connect(self.path)) as db:
                        outro = HistoryQueue(db)
                        outro.accept(outro.due(self.t), payload(q, p, 1, [2]), NOW)
                    return resposta, payload(q, p, 1, [1]) if resposta == 200 else None

                s = self.run_tick(read, n=1)
                self.assertEqual(s["respostas_superadas"], 1)
                self.assertEqual(s["janelas"], {"observada": 1})
                self.assertEqual(
                    self.db.execute("SELECT pedido FROM fila_pedidos").fetchall(),
                    [("2",)],
                )
                self.assertEqual(
                    self.db.execute(
                        "SELECT tentativas,http FROM fila_paginas"
                    ).fetchall(),
                    [(1, 200)],
                )
                self.db.close()
                self.path.unlink()
                self.db = sqlite3.connect(self.path)
                self.q = HistoryQueue(self.db)

    def test_geracao_anterior_nao_recebe_baixa(self):
        self.add(limit=10)
        row = self.q.due(self.t)
        self.run_tick(lambda *args: (500, None))
        self.q.accept(row, payload(HistoryQuery("FARMA", A, B, 10), 1, 1, [1]), NOW)
        self.assertEqual(self.q.summary()["janelas"], {"subdividida": 1, "pendente": 1})
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM fila_pedidos").fetchone()[0], 0
        )

    def test_recibo_e_pedido_da_pagina_anterior_sempre_conferidos(self):
        self.add()

        def ler(q, p, t):
            return 200, payload(q, p, 2, [p])

        self.run_tick(ler, n=1)
        with self.db:
            self.db.execute("UPDATE fila_pedidos SET registro='{}'")
        s = self.run_tick(ler, n=1)
        self.assertEqual(s["janelas"], {"revisao": 1, "pendente": 1})
        self.assertFalse(s["cobertura_comercial_confirmada"])
        self.t += 1801
        self.assertEqual(self.run_tick(ler)["janelas"], {"revisao": 1, "observada": 1})

    def test_resposta_curta_ou_sem_titular_nao_completa_janela(self):
        self.add(limit=10)

        def curta(q, p, t):
            return 200, payload(q, p, 2, [1])

        def sem_titular(q, p, t):
            corpo = payload(q, p, 1, [1])
            corpo["pedidos"][0]["capa"]["codCliente"] = None
            return 200, corpo

        for ler in (curta, sem_titular):
            s = self.run_tick(ler, n=1)
            self.assertEqual(s["janelas"], {"pendente": 1})
            self.assertFalse(self.db.execute("SELECT 1 FROM fila_pedidos").fetchone())
            self.t += 7200

    def test_fail_page_continues_later_page_and_persists_restart(self):
        self.add()
        observed = []

        def read(q, p, t):
            observed.append(p)
            return (500, None) if p == 2 else (200, payload(q, p, 3, [p]))

        s = self.run_tick(read)
        self.assertEqual(observed, [1, 2, 3])
        self.assertEqual(s["paginas"], {"observada": 2, "pendente": 1})
        self.assertFalse(s["publicado"])
        self.assertFalse(s["cobertura_comercial_confirmada"])
        self.db.close()
        self.db = sqlite3.connect(self.path)
        self.q = HistoryQueue(self.db)
        self.t += 1801
        s = self.run_tick(lambda q, p, t: (200, payload(q, p, 3, [p])))
        self.assertEqual(s["janelas"], {"observada": 1})
        self.assertFalse(s["cobertura_comercial_confirmada"])
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM fila_pedidos").fetchone()[0], 3
        )

    def test_shrink_on_500_does_not_mix_generations(self):
        ident = self.add(limit=10)
        self.run_tick(lambda q, p, t: (500, None))
        self.assertEqual(
            self.db.execute(
                "SELECT limite,estado FROM fila_janelas ORDER BY id"
            ).fetchall(),
            [(10, "subdividida"), (1, "pendente")],
        )
        self.assertEqual(
            self.db.execute(
                "SELECT http FROM fila_paginas WHERE janela=?", (ident,)
            ).fetchone()[0],
            500,
        )
        self.t += 1801
        self.assertEqual(
            self.run_tick(lambda q, p, t: (200, payload(q, p, 1, [1])))["estado"],
            "observada",
        )

    def test_total_drift_and_duplicate_require_new_generation(self):
        self.add()
        self.run_tick(lambda q, p, t: (200, payload(q, p, 2, [1])), n=2)
        self.assertEqual(self.q.summary()["janelas"], {"pendente": 1, "revisao": 1})
        self.t += 1801
        self.run_tick(
            lambda q, p, t: (200, payload(q, p, 2 if p == 1 else 3, [p])), n=2
        )
        self.assertEqual(self.q.summary()["janelas"], {"pendente": 1, "revisao": 2})

    def test_reducao_elimina_pagina_e_reabre_primeira_sem_apagar_provas(self):
        self.add()
        self.run_tick(lambda q, p, t: (200, payload(q, p, 2, [1])), n=1)
        anterior = self.db.execute(
            "SELECT recibo FROM fila_paginas WHERE janela=1 AND pagina=1"
        ).fetchone()
        # Um erro, uma resposta incompleta ou outro cursor não provam redução.
        for campo, valor in [
            ("totalPaginas", 2),
            ("limite", 2),
            ("pagina", 1),
            ("totalRegistros", True),
            ("pedidos", [order(1)]),
        ]:

            def invalida(q, p, t, campo=campo, valor=valor):
                return 200, payload(q, p, 1, []) | {campo: valor}

            self.assertEqual(self.run_tick(invalida)["janelas"], {"pendente": 1})
            self.t += 21601
        s = self.run_tick(lambda q, p, t: (200, payload(q, p, 1, [])))
        self.assertEqual(s["janelas"], {"revisao": 1, "pendente": 1})
        self.assertFalse(s["cobertura_comercial_confirmada"])
        self.assertIsNone(self.q.due(self.t + 1799))
        self.db.close()
        self.db = sqlite3.connect(self.path)
        self.q = HistoryQueue(self.db)
        self.t += 1800
        proxima = self.q.due(self.t)
        self.assertEqual((proxima[3], proxima[7]), (2, 1))
        final = self.run_tick(lambda q, p, t: (200, payload(q, p, 1, [2])))
        self.assertEqual(final["janelas"], {"revisao": 1, "observada": 1})
        self.assertFalse(final["publicado"])
        self.assertEqual(
            anterior,
            self.db.execute(
                "SELECT recibo FROM fila_paginas WHERE janela=1 AND pagina=1"
            ).fetchone(),
        )
        self.assertEqual(
            self.db.execute(
                "SELECT janela,pedido FROM fila_pedidos ORDER BY janela"
            ).fetchall(),
            [(1, "1"), (2, "2")],
        )

    def test_reducao_superada_por_outra_sessao_preserva_fechamento(self):
        self.add()
        self.run_tick(lambda q, p, t: (200, payload(q, p, 2, [1])), n=1)

        def ler(q, p, t):
            with closing(sqlite3.connect(self.path)) as db:
                outra = HistoryQueue(db)
                outra.accept(outra.due(self.t), payload(q, p, 2, [2]), NOW)
            return 200, payload(q, p, 1, [])

        s = self.run_tick(ler)
        self.assertEqual(s["janelas"], {"observada": 1})
        self.assertEqual(s["respostas_superadas"], 1)
        self.assertFalse(s["publicado"])

    def test_404_only_official_empty_and_429_stop(self):
        self.add()
        self.add("2026-11-30T11:00:00", A)
        s = self.run_tick(
            lambda q, p, t: (
                404,
                empty_history_envelope(404, HISTORY_EMPTY_MESSAGE, p, q.limit),
            ),
            n=1,
        )
        self.assertEqual(s["janelas"], {"observada": 1, "pendente": 1})
        self.assertEqual(
            self.db.execute(
                "SELECT http FROM fila_paginas WHERE estado='observada'"
            ).fetchone()[0],
            404,
        )
        s = self.run_tick(lambda q, p, t: (429, None))
        self.assertEqual(s["consultas_rodada"], 1)
        self.assertEqual(s["pendencias"], {"HTTP_429": 1})

    def test_recent_enqueued_without_erasing_old(self):
        self.add("2026-11-20T00:00:00", "2026-11-20T01:00:00")
        q = HistoryQuery("FARMA", "2026-11-29", "2026-11-30")
        self.q.enqueue(q, NOW)
        count = self.db.execute("SELECT count(*) FROM fila_janelas").fetchone()[0]
        self.q.enqueue(q, NOW)
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM fila_janelas").fetchone()[0], count
        )
        self.assertTrue(
            self.db.execute(
                "SELECT 1 FROM fila_janelas WHERE fim=?", ("2026-11-30T15:00:00",)
            ).fetchone()
        )

    def test_formato_milisegundos_mesmo_recorte(self):
        self.add()
        self.run_tick(lambda *args: (500, None))
        self.t += 21601
        consultas = []

        def ler(q, p, t):
            consultas.append((q.start, q.api_end))
            return 200, payload(q, p, 1, [1])

        saida = self.run_tick(ler, n=1)
        self.assertEqual(consultas, [(A + ".000", B + ".000")])
        self.assertEqual(saida["janelas"], {"observada": 1})
        self.assertFalse(saida["cobertura_comercial_confirmada"])

    def test_formato_nao_baixa_por_vazio_nem_troca_geracao(self):
        self.add()
        self.run_tick(lambda *args: (500, None))
        self.t += 21601
        saida = self.run_tick(
            lambda q, p, t: (
                404,
                empty_history_envelope(404, HISTORY_EMPTY_MESSAGE, p, q.limit),
            )
        )
        self.assertEqual(saida["janelas"], {"pendente": 1})
        self.assertEqual(saida["pendencias"], {"HTTP_404": 1})

    def test_gateway_preserva_pagina_e_geracao(self):
        self.add(limit=10)
        for code in (502, 503, 504):
            with self.subTest(code=code):
                resultado = self.run_tick(lambda *args, code=code: (code, None))
                self.assertEqual(resultado["janelas"], {"pendente": 1})
                self.assertEqual(resultado["consultas_rodada"], 1)
                self.assertIsNone(self.q.due(self.t))
                self.t += 21601
                self.assertEqual(self.q.due(self.t)[3:5], (1, 10))
        resultado = self.run_tick(lambda q, p, t: (200, payload(q, p, 1, [1])))
        self.assertEqual(resultado["janelas"], {"observada": 1})
        self.assertFalse(resultado["cobertura_comercial_confirmada"])

    def test_timeout_and_other_window(self):
        self.add()
        self.add("2026-11-30T11:00:00", A)

        class ReadTimeout(Exception):
            pass

        def read(q, p, t):
            if q.start == A:
                raise ReadTimeout()
            return 404, empty_history_envelope(404, HISTORY_EMPTY_MESSAGE, p, q.limit)

        s = self.run_tick(read)
        self.assertEqual(s["janelas"], {"observada": 1, "pendente": 1})
        self.assertEqual(s["pendencias"], {"TIMEOUT": 1})

    def test_agenda_faz_duas_leituras_sem_confundir_recibo_com_publicacao(self):
        from nexoflow_hub import transfer_service as svc

        raiz = Path(self.temp.name)
        progress, pending = raiz / "dia", raiz / "pendente"
        query = svc.scheduled_window(NOW.date(), progress, pending)
        err = ProbePending("FALHA_NA_LEITURA_OU_CONCILIACAO")
        err.etapa, err.http = "farmalider_historico", 500

        def responder(_farm, q, p, _timeout):
            return 404, empty_history_envelope(404, HISTORY_EMPTY_MESSAGE, p, q.limit)

        with (
            patch.object(svc, "STATE", raiz),
            patch("nexoflow_hub.history_queue.farmalider_client_from_worker"),
            patch("nexoflow_hub.history_queue._read_page", side_effect=responder),
            patch.object(svc, "run", side_effect=err),
            patch.dict("os.environ", {"HUB_FARMA_HISTORY_QUEUE_ENABLED": "true"}),
        ):
            rodadas = [
                svc.run_scheduled(query, progress, pending, ex, NOW)
                for ex in ("101", "102")
            ]
        self.assertFalse(progress.exists())
        with closing(sqlite3.connect(raiz / "historico-fila.sqlite3")) as db:
            for ex, resultado in zip(("101", "102"), rodadas, strict=True):
                fila = resultado["fila_historico"]
                self.assertFalse(fila["cobertura_comercial_confirmada"])
                self.assertFalse(resultado["recorte_confirmado"])
                self.assertEqual(resultado["estado"], "parcial")
                self.assertNotEqual(resultado["recibo"], fila["recibo"])
                self.assertEqual(
                    db.execute(
                        "SELECT execucao_n8n FROM fila_rodadas WHERE recibo=? AND fim IS NOT NULL",
                        (fila["recibo"],),
                    ).fetchone(),
                    (ex,),
                )
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM fila_paginas WHERE estado='observada'"
                ).fetchone()[0],
                16,
            )

    def test_partial_receipt_keeps_original_conciliation_pending(self):
        from nexoflow_hub import transfer_service as svc

        progress = Path(self.temp.name) / "dia"
        pending = Path(self.temp.name) / "pendente"
        query = svc.scheduled_window(NOW.date(), progress, pending)
        err = ProbePending("FALHA_NA_LEITURA_OU_CONCILIACAO")
        err.etapa = "farmalider_historico"
        err.http = 500
        with (
            patch.object(svc, "STATE", Path(self.temp.name)),
            patch.object(
                svc,
                "history_tick",
                return_value={"recibo": "sintetico", "estado": "parcial"},
            ),
            patch.object(svc, "run", side_effect=err),
            patch.dict("os.environ", {"HUB_FARMA_HISTORY_QUEUE_ENABLED": "true"}),
        ):
            result = svc.run_scheduled(query, progress, pending, "123", NOW)
        self.assertEqual(result["estado"], "parcial")
        self.assertFalse(result["recorte_confirmado"])
        self.assertTrue(pending.exists())
        self.assertFalse(progress.exists())
        db = sqlite3.connect(Path(self.temp.name) / "recibos-conciliacao.sqlite3")
        self.assertEqual(
            db.execute(
                "SELECT estado,recorte_confirmado,http_origem FROM execucoes"
            ).fetchone(),
            ("parcial", 0, 500),
        )
        db.close()


if __name__ == "__main__":
    unittest.main()
