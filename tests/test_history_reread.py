"""Pendências de dado depois de confirmar a última página da janela."""

import io
import sqlite3
import unittest
from contextlib import nullcontext, redirect_stdout
from unittest.mock import Mock, patch

from history_conference import receipts
from order_history import HistoryQuery
from order_history_store import HistoryStore, collect_windows
from run_order_history import run
from tests.test_order_history import NOW, Source, order

LATER = "2026-11-06T20:15:00-03:00"


class DailySource(Source):
    def __init__(self):
        super().__init__([])
        self.by_start = {}

    def get_pedidos_history(self, q, page):
        self.rows = self.by_start[q.start]
        return super().get_pedidos_history(q, page)


class RereadTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.source = DailySource()
        self.store = HistoryStore(self.db, "PET")
        self.a = HistoryQuery("PET", "2026-11-01", "2026-11-01", 1)
        self.b = HistoryQuery("PET", "2026-11-02", "2026-11-02", 1)
        self.source.by_start[self.a.start] = [order(1, day=self.a.start, owner=None)]
        self.source.by_start[self.b.start] = [order(2, day=self.b.start)]

    def collect(self, q, mode="historica", **kwargs):
        return collect_windows(
            self.source, self.store, q, mode=mode, now=kwargs.pop("now", NOW), **kwargs
        )

    def test_incremental_rechecks_completed_window_by_id_in_same_segment(self):
        for segment in ("FARMA", "PET"):
            with self.subTest(segment=segment):
                self.store = HistoryStore(self.db, segment)
                a = HistoryQuery(segment, self.a.start, self.a.end, 1)
                b = HistoryQuery(segment, self.b.start, self.b.end, 1)
                self.source.by_start[a.start] = [
                    order(1, segment=segment, day=a.start, owner=None)
                ]
                self.source.by_start[b.start] = [order(2, segment=segment, day=b.start)]
                first = self.collect(a)
                self.assertEqual(first["status"], "extraida")
                self.assertEqual(first["pendencias"], 1)
                self.source.by_start[a.start][0]["capa"]["codCliente"] = 10
                clean = self.collect(b)
                self.assertEqual(clean["pendencias"], 1)
                self.assertEqual(clean["pendencias_solicitadas"], 0)
                self.assertEqual(
                    self.collect(b, "incremental", resume_pending=False)["pendencias"],
                    1,
                )
                result = self.collect(b, "incremental", now=LATER)
                self.assertEqual(result["pages_this_run"], 2)
                self.assertEqual(result["pendencias"], 0)
                self.assertEqual(result["faturamento_centavos"], 16000)
                self.assertEqual(result["execution"]["atualizados"], 1)
                self.assertEqual(
                    self.db.execute(
                        "SELECT first_seen,updated FROM history_orders WHERE segment=? AND id='1'",
                        (segment,),
                    ).fetchone(),
                    (NOW, LATER),
                )
                self.assertEqual(
                    self.db.execute(
                        "SELECT state,changed FROM history_run_receipts WHERE run=? AND segment=? AND id='1'",
                        (result["execution"]["execucao_id"], segment),
                    ).fetchone(),
                    ("valido", 1),
                )
                self.assertEqual(self.collect(b, "incremental")["pages_this_run"], 1)
                self.assertEqual(self.collect(a, "reconciliacao")["pages_this_run"], 0)

    def test_upgrade_keeps_unseen_pending_out_of_publisher_receipt(self):
        self.collect(self.a)
        with self.db:
            self.db.execute(
                "UPDATE history_seen SET page=0 WHERE window_key=?", (self.a.key,)
            )
        for _ in range(2):
            self.store = HistoryStore(self.db, self.a.segment)
            self.assertEqual(self.store.pending_count([self.a.key]), 1)
            self.assertEqual(
                receipts(self.store)["janelas"][0]["ids_unicos_observados"], 0
            )
        self.source.by_start[self.a.start][0]["capa"]["codCliente"] = 10
        self.assertEqual(self.collect(self.a, "reconciliacao")["pendencias"], 0)
        self.assertEqual(receipts(self.store)["janelas"][0]["ids_unicos_observados"], 1)
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM history_deferred").fetchone()[0], 0
        )

    def test_reconciliation_retains_unseen_issue_and_resumes_page_after_interruption(
        self,
    ):
        self.collect(self.a)
        self.source.by_start[self.a.start] = []
        empty = self.collect(self.a, "reconciliacao")
        self.assertEqual(empty["pages_this_run"], 1)
        self.assertEqual(empty["received"], 0)
        self.assertEqual(receipts(self.store)["janelas"][0]["ids_unicos_observados"], 0)
        self.assertEqual(empty["audit"]["ids_unicos_janelas_persistidas"], 0)
        self.assertEqual(empty["pendencias_solicitadas"], 1)
        self.source.by_start[self.a.start] = [
            order(3, day=self.a.start),
            order(1, day=self.a.start),
        ]
        partial = self.collect(self.a, "reconciliacao", max_pages=1)
        self.assertEqual(partial["next_page"], 2)
        self.assertEqual(partial["pendencias_solicitadas"], 1)
        page = self.source.get_pedidos_history(self.a, 2)
        with self.assertRaises(RuntimeError):
            self.store.commit_page(
                self.a,
                2,
                page,
                now=LATER,
                mode="reconciliacao",
                interrupt=Mock(side_effect=RuntimeError()),
            )
        self.assertEqual(self.store.state(self.a)["next_page"], 2)
        self.assertEqual(self.store.totals()["pendencias"], 1)
        self.assertEqual(self.store.totals()["faturamento_centavos"], 8000)
        self.assertFalse(self.db.execute("SELECT 1 FROM history_revisions").fetchone())
        final = self.collect(self.a, "reconciliacao", now=LATER)
        self.assertEqual(self.source.calls[-1][-1], 2)
        self.assertEqual(final["pendencias_solicitadas"], 0)
        self.assertEqual(final["faturamento_centavos"], 16000)
        self.assertEqual(final["execution"]["atualizados"], 1)

    def test_budget_rotates_persistent_issues_and_keeps_current_window_eligible(self):
        self.source.by_start[self.b.start][0]["capa"]["codCliente"] = None
        self.collect(self.a)
        self.collect(self.b)
        for time, skipped in [(LATER, 1), ("2026-11-06T21:00:00-03:00", 0)]:
            result = self.collect(self.b, "incremental", now=time, max_pages=1)
            self.assertEqual(result["solicitadas_adiadas"], skipped)
        self.assertEqual(
            [c[1] for c in self.source.calls[-2:]], [self.a.start, self.b.start]
        )
        self.assertEqual(self.store.totals()["pendencias"], 2)

    def test_failed_restart_preserves_last_receipt_and_other_segment(self):
        self.collect(self.a)
        earlier = self.store.state(self.a)
        farma = HistoryStore(self.db, "FARMA")
        q = HistoryQuery("FARMA", self.a.start, self.a.end, 1)
        collect_windows(
            Source([order(segment="FARMA", owner=None, day=q.start)]), farma, q, now=NOW
        )
        with (
            patch.object(self.source, "get_pedidos_history", side_effect=TimeoutError),
            self.assertRaises(TimeoutError),
        ):
            self.collect(self.a, "reconciliacao")
        self.assertEqual(self.store.state(self.a), earlier)
        self.assertEqual(len(receipts(self.store)["execucoes"]), 1)
        self.source.by_start[self.a.start][0]["capa"]["codCliente"] = 10
        result = self.collect(self.a, "incremental", now=LATER)
        self.assertEqual(result["pages_this_run"], 1)
        self.assertEqual(result["faturamento_centavos"], 8000)
        self.assertEqual(farma.totals()["pendencias"], 1)
        self.assertEqual(farma.totals()["faturamento_centavos"], 0)

    def test_old_closing_cannot_be_reopened_by_automatic_reread(self):
        self.source.by_start[self.a.start][0]["capa"]["codCliente"] = 10
        self.collect(self.a)
        later = "2026-12-04T20:00:00-03:00"
        self.source.by_start[self.a.start][0]["capa"]["status"] = 3
        blocked = self.collect(self.a, "incremental", now=later)
        self.assertEqual(blocked["pendencias_solicitadas"], 1)
        self.assertEqual(blocked["faturamento_centavos"], 8000)
        self.assertEqual(
            self.collect(self.b, "incremental", now=later)["pages_this_run"], 1
        )
        reconciled = self.collect(self.a, "reconciliacao", now=later)
        self.assertEqual(reconciled["pendencias_solicitadas"], 0)
        self.assertEqual(reconciled["faturamento_centavos"], 8000)

    def test_clean_cli_exit_is_independent_of_another_window(self):
        self.collect(self.a)
        with (
            patch("customer_observations.connect", return_value=nullcontext(self.db)),
            patch("recompra_lock.state_lock", return_value=nullcontext()),
            patch(
                "nexo_cli._make_farmalider_client",
                return_value=Mock(
                    get_pedidos_history=self.source.get_pedidos_history,
                    get_clientes_segmento=Mock(return_value=[]),
                ),
            ),
            patch(
                "nexo_cli._make_weni_client",
                return_value=Mock(iter_contacts=Mock(return_value=[])),
            ),
            patch("runtime_profile.segment", return_value="PET"),
            redirect_stdout(io.StringIO()),
        ):
            for query, code in [(self.a, 3), (self.b, 0)]:
                self.assertEqual(
                    run.__wrapped__(
                        ["--inicio", query.start, "--fim", query.end, "--limite", "1"]
                    ),
                    code,
                )
