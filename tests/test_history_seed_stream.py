"""Releitura do histórico local sem materializar toda a carteira."""

import json
import sqlite3
import unittest
from types import SimpleNamespace

from order_history import HistoryError
from order_history_store import HistoryStore
from tests.test_order_history import NOW, order


class HistorySeedStreamTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute(
            "CREATE TABLE orders(id TEXT PRIMARY KEY, payload TEXT, last_seen TEXT)"
        )
        self.store = HistoryStore(self.db, "PET")

    def snapshot(self, oid, header=None, segment="PET"):
        data = order(header or oid, segment=segment)
        payload = {"ultimoPedido": data["capa"], "itens": data["itens"]}
        self.db.execute(
            "INSERT INTO orders VALUES (?,?,?)", (str(oid), json.dumps(payload), NOW)
        )

    def test_repeated_read_skips_known_snapshots_with_one_select(self):
        for i in range(1, 101):
            self.snapshot(i)
        self.store.seed_observations(NOW)
        saved = self.store.totals()
        self.assertEqual(saved["pedidos_validos"], 100)
        self.db.execute("UPDATE orders SET payload='invalid'")
        sql = []
        self.db.set_trace_callback(sql.append)
        self.store.seed_observations(NOW)
        self.db.set_trace_callback(None)
        self.assertEqual(sum(q.lstrip().upper().startswith("SELECT") for q in sql), 2)
        self.assertEqual(saved, self.store.totals())

    def test_segment_and_id_isolation(self):
        self.snapshot(1, segment="FARMA")
        self.snapshot(2, segment="PET")
        self.store.seed_observations(NOW)
        self.assertEqual([r["id"] for r in self.store.records()], ["2"])
        self.snapshot(3, header=2)
        with self.assertRaisesRegex(HistoryError, "OBSERVACAO_ID_DIVERGENTE"):
            self.store.seed_observations(NOW)
        self.assertEqual([r["id"] for r in self.store.records()], ["2"])

    def test_interruption_of_contact_stream_cannot_remove_previous_link(self):
        self.snapshot(1)
        self.store.seed_observations(NOW)
        directory = SimpleNamespace(segment="PET", by_id={"10": {"cpf": "52998224725"}})
        self.store.link(
            directory, iter([{"uuid": "test", "fields": {"cpf": "52998224725"}}])
        )
        before = list(self.store.records())
        self.assertEqual(before[0]["contact_uuid"], "test")

        def interrupted():
            yield {"uuid": "other", "fields": {}}
            raise TimeoutError

        with self.assertRaises(TimeoutError):
            self.store.link(directory, interrupted())
        self.assertEqual(list(self.store.records()), before)

    def test_official_owner_may_fill_gap_but_not_replace_another(self):
        from order_history import HistoryQuery
        from order_history_store import collect
        from tests.test_order_history import Source

        for segment in ("FARMA", "PET"):
            store = HistoryStore(self.db, segment)
            q = HistoryQuery(segment, "2026-11-01", "2026-11-06", 100)
            for owner, missing, amount in (
                (None, 1, 0),
                (10, 0, 8000),
                (10, 0, 8000),
                (11, 1, 8000),
            ):
                with self.subTest(segment=segment, customer=owner):
                    result = collect(
                        Source([order(1, segment=segment, owner=owner)]),
                        store,
                        q,
                        now=NOW,
                        restart=True,
                    )
                    self.assertEqual(result["pendencias"], missing)
                    self.assertEqual(result["faturamento_centavos"], amount)
                    self.assertEqual(
                        next(store.records())["owner"], "10" if amount else ""
                    )
