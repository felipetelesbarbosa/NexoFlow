"""Retomada privada das classificações Flows de uma reprodução FARMA."""

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime
from uuid import UUID

from .real_read_transport import ProbePending


class ClassificationPending(ProbePending):
    def __init__(self, reason, progress):
        super().__init__(reason)
        self.progress = progress


class ClassificationCheckpoint:
    def __init__(self, directory, context, events):
        # As posições das URNs só têm significado para exatamente este conjunto de eventos.
        payload = json.dumps([context, sorted(events.items())], sort_keys=True).encode()
        self.generation = hashlib.sha256(payload).hexdigest()
        self.path = directory / "classificacoes-weni.sqlite3"
        fd = os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600)
        os.close(fd)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS classificacoes (
                geracao TEXT, posicao INTEGER, resultado TEXT NOT NULL,
                criado INTEGER NOT NULL DEFAULT (unixepoch()), PRIMARY KEY(geracao,posicao))""")
            db.execute("""DELETE FROM classificacoes WHERE geracao IN (
                SELECT geracao FROM classificacoes GROUP BY geracao HAVING min(criado) <= unixepoch()-86400)""")

    def alias(self, identity):
        from delivery_spreadsheets import _uuid

        canonical = _uuid(identity)
        if not canonical:
            return ""
        digest = hashlib.sha256((self.generation + canonical).encode()).digest()
        return str(UUID(bytes=digest[:16], version=4))

    def read(self, index):
        from meta_ads_attribution import Conversation

        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                "SELECT resultado FROM classificacoes WHERE geracao=? AND posicao=?",
                (self.generation, index),
            ).fetchone()
        if row is None:
            return None
        return tuple(
            Conversation(
                alias, datetime.fromisoformat(start), datetime.fromisoformat(end), human
            )
            for alias, start, end, human in json.loads(row[0])
        )

    def save(self, index, conversations):
        from meta_ads_attribution import Conversation

        normalized = tuple(
            Conversation(self.alias(c.identity), c.opened, c.closed, c.human)
            for c in conversations
        )
        rows = [
            (c.identity, c.opened.isoformat(), c.closed.isoformat(), c.human)
            for c in normalized
        ]
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "INSERT INTO classificacoes(geracao,posicao,resultado) VALUES(?,?,?)",
                (self.generation, index, json.dumps(rows)),
            )
        return normalized

    def finish(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM classificacoes WHERE geracao=?", (self.generation,))
