"""Recibos agregados das fontes, consultáveis durante e depois de outra leitura."""

import json
import sqlite3
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from uuid import uuid4


def valid_execution(value):
    return value.isascii() and value.isdecimal() and len(value) <= 20


def connection(directory, *, readonly=False):
    path = Path(directory) / "recibos.sqlite3"
    if readonly:
        return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    directory.mkdir(exist_ok=True, parents=True)
    db = sqlite3.connect(path)
    db.execute("""CREATE TABLE IF NOT EXISTS tentativas (
        etapa TEXT, execucao TEXT, recibo TEXT NOT NULL UNIQUE, documento TEXT NOT NULL,
        PRIMARY KEY(etapa,execucao))""")
    return db


def reserve(directory, name, execution, now, *, state="em_execucao"):
    initial = dict(
        etapa=name,
        execucao_n8n=execution,
        recibo=str(uuid4()),
        origem="hub",
        corte_belem=now.isoformat(),
        estado=state,
        ambiente="producao",
        segmento="FARMA",
        publicado=False,
    )
    with closing(connection(directory)) as db, db:
        db.execute(
            "INSERT OR IGNORE INTO tentativas VALUES (?,?,?,?)",
            (name, execution, initial["recibo"], json.dumps(initial)),
        )
        if state == "em_execucao":
            # O chamador adquiriu a trava deste serviço. Uma rodada anterior
            # que ainda consta aberta foi interrompida antes de concluir.
            db.execute(
                """UPDATE tentativas SET documento=json_set(documento,
                '$.estado','parcial','$.motivo','LEITURA_INTERROMPIDA')
                WHERE etapa=? AND execucao<>? AND json_extract(documento,'$.estado')='em_execucao'""",
                (name, execution),
            )
        return json.loads(
            db.execute(
                "SELECT documento FROM tentativas WHERE etapa=? AND execucao=?",
                (name, execution),
            ).fetchone()[0]
        )


def finish(directory, report):
    with closing(connection(directory)) as db, db:
        db.execute(
            "UPDATE tentativas SET documento=? WHERE recibo=?",
            (json.dumps(report), report["recibo"]),
        )


def lookup(directory, name, identifier=None):
    if not (directory / "recibos.sqlite3").is_file():
        return None
    with closing(connection(directory, readonly=True)) as db:
        if identifier is None:
            row = db.execute(
                "SELECT documento FROM tentativas WHERE etapa=? ORDER BY rowid DESC LIMIT 1",
                (name,),
            ).fetchone()
        else:
            row = db.execute(
                "SELECT documento FROM tentativas WHERE etapa=? AND (execucao=? OR recibo=?)",
                (name, identifier, identifier),
            ).fetchone()
    return json.loads(row[0]) if row else None


def period_result(directory, revision, first, last):
    if not (directory / "recibos.sqlite3").is_file():
        return None
    with closing(connection(directory, readonly=True)) as db:
        row = db.execute(
            """SELECT json_extract(documento,'$.comercial') FROM tentativas
             WHERE etapa='meta' AND json_extract(documento,'$.comercial.revisao')=?
               AND json_extract(documento,'$.comercial.inicio')=?
               AND json_extract(documento,'$.comercial.fim')=?
             ORDER BY rowid DESC LIMIT 1""",
            (str(revision), str(first), str(last)),
        ).fetchone()
    return json.loads(row[0]) if row else None


def confirmed_no_media(directory, revision, first, last):
    """Cada dia precisa de leitura completa da conta, na própria revisão."""
    if not (directory / "recibos.sqlite3").is_file():
        return False
    pending = {
        (first + timedelta(days=offset)).isoformat()
        for offset in range((last - first).days + 1)
    }
    with closing(connection(directory, readonly=True)) as db:
        for start, end, days, observed_revision in db.execute(
            """
            SELECT json_extract(documento,'$.inicio'),json_extract(documento,'$.fim'),
                   json_extract(documento,'$.dias_com_midia_na_conta'),json_extract(documento,'$.comercial.revisao')
              FROM tentativas WHERE etapa='meta'
               AND json_extract(documento,'$.leitura_midia')='concluida'
               AND json_extract(documento,'$.inicio')<=? AND json_extract(documento,'$.fim')>=?
             ORDER BY rowid DESC""",
            (str(last), str(first)),
        ):
            covered = {day for day in pending if start <= day <= end}
            if not covered:
                continue
            if days is None or covered.intersection(json.loads(days)):
                return False
            if observed_revision != str(revision):
                continue
            pending -= covered
            if not pending:
                return True
    return False
