"""Recibos agregados das fontes, consultáveis durante e depois de outra leitura."""

import json
import sqlite3
from contextlib import closing
from datetime import date, timedelta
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
               AND json_extract(documento,'$.ambiente')='producao'
               AND json_extract(documento,'$.segmento')='FARMA'
               AND json_extract(documento,'$.comercial.inicio')=?
               AND json_extract(documento,'$.comercial.fim')=?
             ORDER BY rowid DESC LIMIT 1""",
            (str(revision), str(first), str(last)),
        ).fetchone()
    return json.loads(row[0]) if row else None


def confirmed_no_media(directory, revision, version, first, last):
    """Ausência de mídia exige intervalo lido e prova comercial da mesma publicação."""
    if not (directory / "recibos.sqlite3").is_file() or not 0 <= (last - first).days < 366:
        return False
    pending = {first + timedelta(days=i) for i in range((last - first).days + 1)}
    with closing(connection(directory, readonly=True)) as db:
        for (raw,) in db.execute(
            """
            SELECT documento FROM tentativas WHERE etapa='meta'
              AND json_extract(documento,'$.leitura_midia')='concluida'
              AND json_extract(documento,'$.inicio')<=? AND json_extract(documento,'$.fim')>=?
            ORDER BY rowid DESC""",
            (str(last), str(first)),
        ):
            record = json.loads(raw)
            if record.get("ambiente") != "producao" or record.get("segmento") != "FARMA":
                continue
            try:
                start, end = date.fromisoformat(record["inicio"]), date.fromisoformat(record["fim"])
                covered = {d for d in pending if start <= d <= end}
                if not covered:
                    continue
                # Uma mídia observada mais recentemente impede reaproveitar
                # um zero anterior, mesmo enquanto a conciliação estiver aberta.
                days = record.get("dias_com_midia_na_conta")
                if not isinstance(days, list) or any(date.fromisoformat(d) in covered for d in days):
                    return False
                proof = record.get("comercial")
                if not isinstance(proof, dict) or proof.get("revisao") != str(revision):
                    continue
                if (proof.get("versao") != version or record.get("estado") != "conferido"
                        or proof.get("situacao") != "sem_veiculacao"
                        or proof.get("investimento_brl") != "0.00"
                        or type(record.get("linhas_observadas")) is not int
                        or record["linhas_observadas"] != 0 or days):
                    return False
                a, b = date.fromisoformat(proof["inicio"]), date.fromisoformat(proof["fim"])
                pending -= {d for d in covered if a <= d <= b}
                if not pending:
                    return True
            except (ValueError, KeyError, TypeError):
                return False
    return False
