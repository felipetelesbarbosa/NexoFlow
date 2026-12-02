"""Recibos agregados das fontes, consultáveis durante e depois de outra leitura."""

import json
import sqlite3
from contextlib import closing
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
            """SELECT documento FROM tentativas
               WHERE etapa='meta' AND json_extract(documento,'$.comercial.revisao')=?
               AND ((json_extract(documento,'$.comercial.inicio')=? AND json_extract(documento,'$.comercial.fim')=?)
                 OR (json_extract(documento,'$.inicio')<=? AND json_extract(documento,'$.fim')>=?))
               ORDER BY (json_extract(documento,'$.comercial.inicio')=? AND json_extract(documento,'$.comercial.fim')=?) DESC,rowid DESC LIMIT 1""",
            (
                str(revision),
                str(first),
                str(last),
                str(first),
                str(last),
                str(first),
                str(last),
            ),
        ).fetchone()
    if not row:
        return None
    report = json.loads(row[0])
    commercial = report["comercial"]
    if commercial["inicio"] == str(first) and commercial["fim"] == str(last):
        return commercial
    days = report.get("dias_com_midia_na_conta")
    if isinstance(days, list) and not any(
        str(first) <= day <= str(last) for day in days
    ):
        return {"versao": commercial["versao"], "situacao": "sem_veiculacao"}
    return None
