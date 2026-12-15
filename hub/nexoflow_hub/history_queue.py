"""FARMA: fila privada de observações paginadas, sem publicação ou escrita comercial.

A origem não fornece snapshot/cursor estável. Páginas de tentativas diferentes são
observações; mesmo com cardinalidade fechada não autorizam READY nem mutações Weni.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from contextlib import closing
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from order_history import (
    HistoryQuery,
    digest,
    empty_history_envelope,
    normalize_order,
    page_envelope,
)
from pedido_utils import BUSINESS_TIMEZONE

from .farma_read_probe import EXTERNAL, farmalider_client_from_worker
from .real_read_transport import ProbePending

SCHEMA = """
CREATE TABLE IF NOT EXISTS fila_janelas (
 id INTEGER PRIMARY KEY, inicio TEXT NOT NULL, fim TEXT NOT NULL,
 geracao INTEGER NOT NULL, limite INTEGER NOT NULL,
 estado TEXT NOT NULL DEFAULT 'pendente', total INTEGER, paginas INTEGER,
 UNIQUE(inicio,fim,geracao));
CREATE TABLE IF NOT EXISTS fila_paginas (
 janela INTEGER NOT NULL REFERENCES fila_janelas(id), pagina INTEGER NOT NULL,
 estado TEXT NOT NULL DEFAULT 'pendente', tentativas INTEGER NOT NULL DEFAULT 0,
 retomar REAL NOT NULL DEFAULT 0, http INTEGER, motivo TEXT, recebido INTEGER,
 observado TEXT, recibo TEXT, PRIMARY KEY(janela,pagina));
CREATE TABLE IF NOT EXISTS fila_pedidos (
 janela INTEGER NOT NULL, pagina INTEGER NOT NULL, pedido TEXT NOT NULL,
 registro TEXT NOT NULL, PRIMARY KEY(janela,pagina,pedido),
 FOREIGN KEY(janela,pagina) REFERENCES fila_paginas(janela,pagina));
CREATE TABLE IF NOT EXISTS fila_rodadas (
 recibo TEXT PRIMARY KEY, execucao_n8n TEXT, inicio TEXT NOT NULL,
 fim TEXT, resumo TEXT);
"""


def _local_hour(dt):
    return dt.astimezone(BUSINESS_TIMEZONE).replace(
        minute=0, second=0, microsecond=0, tzinfo=None
    )


def _text(dt):
    return dt.isoformat(timespec="seconds")


def _pagina_removida(payload, page, limit):
    # Só evidencia mudança de paginação. Nunca vale como página lida.
    if not isinstance(payload, dict) or payload.get("pedidos") != []:
        return False
    if any(
        type(payload.get(key)) is not int
        for key in ("pagina", "limite", "totalRegistros", "totalPaginas")
    ):
        return False
    total, pages = payload["totalRegistros"], payload["totalPaginas"]
    return (
        payload["pagina"] == page
        and payload["limite"] == limit
        and total >= 0
        and (pages == (total + limit - 1) // limit or (total == 0 and pages == 1))
        and page > max(1, pages)
    )


class HistoryQueue:
    def __init__(self, db):
        self.db = db
        self.superadas = 0
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript(SCHEMA)

    def _new(self, start, end, generation, limit):
        cursor = self.db.execute(
            "INSERT INTO fila_janelas(inicio,fim,geracao,limite) VALUES(?,?,?,?)",
            (start, end, generation, limit),
        )
        self.db.execute(
            "INSERT INTO fila_paginas(janela,pagina) VALUES(?,1)", (cursor.lastrowid,)
        )
        return cursor.lastrowid

    def enqueue(self, query, cutoff):
        # Horas fechadas, fronteira compartilhada (não presumir inclusão/exclusão).
        # A janela recente continua entrando mesmo quando um recorte antigo falha.
        now = _local_hour(cutoff)
        start = _local_hour(query.start_at)
        old_end = min(
            now,
            _local_hour(query.end_at) + timedelta(hours=1),
            start + timedelta(days=7),
        )
        ranges = ((start, old_end), (now - timedelta(hours=24), now))
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            for first, last in ranges:
                while first < last:
                    second = first + timedelta(hours=1)
                    a, b = _text(first), _text(second)
                    if not self.db.execute(
                        "SELECT 1 FROM fila_janelas WHERE inicio=? AND fim=?", (a, b)
                    ).fetchone():
                        self._new(a, b, 1, 10)
                    first = second

    def due(self, now, *, mais_antiga=False):
        return self.db.execute(
            """SELECT j.id,j.inicio,j.fim,j.geracao,j.limite,j.total,j.paginas,
                                      p.pagina,p.tentativas,p.retomar
            FROM fila_janelas j JOIN fila_paginas p ON p.janela=j.id
            WHERE j.estado='pendente' AND p.estado='pendente' AND p.retomar<=?
              AND NOT EXISTS (
                SELECT 1 FROM fila_janelas nova
                WHERE nova.inicio=j.inicio AND nova.fim=j.fim
                  AND nova.geracao>j.geracao)
            ORDER BY CASE WHEN ? THEN CASE WHEN p.tentativas>0 THEN 0 ELSE 1 END END,
                     CASE WHEN ? AND p.tentativas>0 THEN p.retomar END,
                     p.tentativas, j.fim DESC,p.pagina LIMIT 1""",
            (now, mais_antiga, mais_antiga),
        ).fetchone()

    def _ainda_pendente(self, row):
        # Reservar o escritor somente depois do HTTP. Uma segunda conexão pode
        # ter avançado, adiado ou substituído a página durante a consulta.
        self.db.execute("BEGIN IMMEDIATE")
        atual = self.db.execute(
            """SELECT j.id,j.inicio,j.fim,j.geracao,j.limite,j.total,j.paginas,
                      p.pagina,p.tentativas,p.retomar
               FROM fila_janelas j JOIN fila_paginas p ON p.janela=j.id
               WHERE j.id=? AND p.pagina=? AND j.estado='pendente'
                 AND p.estado='pendente' AND NOT EXISTS (
                    SELECT 1 FROM fila_janelas nova
                    WHERE nova.inicio=j.inicio AND nova.fim=j.fim
                      AND nova.geracao>j.geracao)""",
            (row[0], row[7]),
        ).fetchone()
        if atual != row:
            self.superadas += 1
            return False
        return True

    def _comprovada(self, ident, query, total, pages):
        # Manter o formato de recibo da versão anterior. A ordem da resposta
        # corresponde à ordem de inserção dos itens de cada página.
        cursor = self.db.execute(
            """SELECT pagina,recebido,recibo FROM fila_paginas
               WHERE janela=? ORDER BY pagina""",
            (ident,),
        )
        vistas = set()
        quantidade = 0
        for numero, recebido, recibo in cursor:
            quantidade += 1
            esperado = min(query.limit, total - (numero - 1) * query.limit)
            if numero != quantidade or esperado != recebido:
                return False
            itens = []
            for pedido, valor in self.db.execute(
                """SELECT pedido,registro FROM fila_pedidos
                   WHERE janela=? AND pagina=? ORDER BY rowid""",
                (ident, numero),
            ):
                try:
                    registro = json.loads(valor)
                except (ValueError, TypeError, RecursionError):
                    return False
                if (
                    not isinstance(registro, dict)
                    or registro.get("id") != pedido
                    or registro.get("segment") != "FARMA"
                    or registro.get("state") not in ("valido", "cancelado")
                    or not registro.get("owner")
                    or not query.contains(registro.get("date"))
                    or pedido in vistas
                ):
                    return False
                vistas.add(pedido)
                itens.append(registro)
            if len(itens) != esperado or digest(itens) != recibo:
                return False
        return quantidade == max(1, pages) and len(vistas) == total

    def _fail(self, row, now, http, reason, *, split=False):
        ident, a, b, generation, limit, _, _, page, attempts, _ = row
        delay = min(6 * 3600, 1800 * 2 ** min(attempts, 4))
        with self.db:
            if not self._ainda_pendente(row):
                return
            self.db.execute(
                """UPDATE fila_paginas SET tentativas=tentativas+1,retomar=?,http=?,motivo=?,observado=?
                WHERE janela=? AND pagina=?""",
                (
                    now + delay,
                    http,
                    reason,
                    datetime.fromtimestamp(now, UTC).isoformat(),
                    ident,
                    page,
                ),
            )
            if split and limit > 1:
                # Nova geração integral com limite 1; não misturar cursores nem
                # descartar os recibos/observações da tentativa anterior.
                self.db.execute(
                    "UPDATE fila_janelas SET estado='subdividida' WHERE id=?", (ident,)
                )
                new = self._new(a, b, generation + 1, 1)
                # Permitir outras janelas avançarem antes de insistir na origem.
                self.db.execute(
                    "UPDATE fila_paginas SET retomar=? WHERE janela=?",
                    (now + 1800, new),
                )

    def accept(self, row, payload, observed, http=200):
        (
            ident,
            a,
            b,
            generation,
            limit,
            expected_total,
            expected_pages,
            page,
            _,
            _,
        ) = row
        query = HistoryQuery("FARMA", a, b, limit)
        if (
            http == 200
            and expected_pages is not None
            and page <= expected_pages
            and _pagina_removida(payload, page, limit)
        ):
            # A página antiga saiu do intervalo. Recomeçar pela primeira na
            # nova geração, sob a mesma conferência transacional de deriva.
            rows, total, pages = [], payload["totalRegistros"], payload["totalPaginas"]
        else:
            rows, total, pages = page_envelope(payload, query, page)
        if pages > 500:
            raise ProbePending("FILA_LIMITE_DE_PAGINAS")
        if expected_total is not None and (total, pages) != (
            expected_total,
            expected_pages,
        ):
            # Totais divergentes invalidam a união. Preservar a geração anterior.
            with self.db:
                if not self._ainda_pendente(row):
                    return
                self.db.execute(
                    "UPDATE fila_janelas SET estado='revisao' WHERE id=?", (ident,)
                )
                new = self._new(a, b, generation + 1, limit)
                self.db.execute(
                    "UPDATE fila_paginas SET retomar=? WHERE janela=?",
                    (observed.timestamp() + 1800, new),
                )
            return
        if len(rows) != min(limit, total - (page - 1) * limit):
            raise ProbePending("FILA_PAGINA_INCOMPLETA")
        records = []
        for raw in rows:
            header = raw["capa"]
            if str(header.get("segmento", "")).upper() != "FARMA" or not query.contains(
                header.get("emissao")
            ):
                raise ProbePending("FILA_CONTEXTO_DIVERGENTE")
            record = normalize_order(raw, "FARMA", observed.isoformat())
            if record["state"] not in ("valido", "cancelado"):
                raise ProbePending("FILA_PEDIDO_INCOMPLETO")
            records.append(record)
        with self.db:
            if not self._ainda_pendente(row):
                return
            self.db.execute(
                "UPDATE fila_janelas SET total=?,paginas=? WHERE id=?",
                (total, pages, ident),
            )
            self.db.executemany(
                "INSERT OR IGNORE INTO fila_paginas(janela,pagina) VALUES(?,?)",
                [(ident, i) for i in range(1, max(1, pages) + 1)],
            )
            self.db.executemany(
                "INSERT INTO fila_pedidos VALUES(?,?,?,?)",
                [
                    (
                        ident,
                        page,
                        r["id"],
                        json.dumps(r, ensure_ascii=False, separators=(",", ":")),
                    )
                    for r in records
                ],
            )
            self.db.execute(
                """UPDATE fila_paginas SET estado='observada',tentativas=tentativas+1,http=?,motivo=NULL,
                observado=?,recebido=?,recibo=? WHERE janela=? AND pagina=?""",
                (
                    http,
                    observed.isoformat(),
                    len(records),
                    digest(records),
                    ident,
                    page,
                ),
            )
            pending = self.db.execute(
                "SELECT count(*) FROM fila_paginas WHERE janela=? AND estado!='observada'",
                (ident,),
            ).fetchone()[0]
            if not pending:
                if self._comprovada(ident, query, total, pages):
                    self.db.execute(
                        "UPDATE fila_janelas SET estado='observada' WHERE id=?",
                        (ident,),
                    )
                else:
                    self.db.execute(
                        "UPDATE fila_janelas SET estado='revisao' WHERE id=?", (ident,)
                    )
                    new = self._new(a, b, generation + 1, limit)
                    self.db.execute(
                        "UPDATE fila_paginas SET retomar=? WHERE janela=?",
                        (observed.timestamp() + 1800, new),
                    )

    def summary(self):
        windows = dict(
            self.db.execute("SELECT estado,count(*) FROM fila_janelas GROUP BY estado")
        )
        pages = dict(
            self.db.execute("""SELECT p.estado,count(*) FROM fila_paginas p JOIN fila_janelas j ON j.id=p.janela
            WHERE j.estado IN ('pendente','observada') GROUP BY p.estado""")
        )
        pending_codes = dict(
            self.db.execute("""SELECT coalesce(p.motivo,'AGUARDANDO'),count(*) FROM fila_paginas p
            JOIN fila_janelas j ON j.id=p.janela WHERE j.estado='pendente' AND p.estado='pendente' GROUP BY 1""")
        )
        return {
            "janelas": windows,
            "respostas_superadas": self.superadas,
            "paginas": pages,
            "pendencias": pending_codes,
            "estado": "parcial" if windows.get("pendente", 0) else "observada",
            "publicado": False,
            "cobertura_comercial_confirmada": False,
        }


def _read_page(farm, query, page, timeout):
    # Mesmo transporte GET privado do serviço. Uma chamada; não repetir sem orçamento.
    session = farm._get_session()
    with session.get(
        EXTERNAL + "/api/Delivery/pedidos/farma",
        params={
            "dataInicio": query.start,
            "dataFim": query.api_end,
            "pagina": page,
            "limite": query.limit,
            "token": farm.token,
        },
        timeout=(min(30, timeout), min(45, timeout)),
        allow_redirects=False,
        verify=True,
    ) as response:
        code = response.status_code
        if code == 200:
            return code, response.json()
        if code == 404:
            return code, empty_history_envelope(code, response.text, page, query.limit)
        return code, None


def process(
    queue,
    reader,
    *,
    max_requests=8,
    max_seconds=120,
    clock=time.time,
    monotonic=time.monotonic,
    reservar_antigas=False,
):
    queue.superadas = 0
    deadline = monotonic() + max_seconds
    requests = 0
    while requests < max_requests and monotonic() < deadline:
        # A primeira vaga continua na política atual. Intercalar protege a
        # leitura recente mesmo se o orçamento de tempo acabar antes da oitava.
        antiga = reservar_antigas and requests in (1, 3, 5, 7)
        row = queue.due(clock(), mais_antiga=antiga)
        if row is None:
            break
        _, a, b, _, limit, _, _, page, _, _ = row
        query = HistoryQuery("FARMA", a, b, limit)
        # Alternar a representação no próprio orçamento após erro de origem.
        # Não mudar a hora civil, a geração, o tamanho ou a posição.
        alternar = (
            limit == 1
            and row[8] % 2 == 1
            and len(a) == len(b) == 19
            and queue.db.execute(
                "SELECT http FROM fila_paginas WHERE janela=? AND pagina=?",
                (row[0], page),
            ).fetchone()
            == (500,)
        )
        if alternar:
            query = HistoryQuery("FARMA", a + ".000", b + ".000", limit)
        requests += 1
        try:
            code, payload = reader(query, page, max(1, deadline - monotonic()))
            now = clock()
            if alternar and (
                code == 404
                or (
                    code == 200
                    and (
                        not isinstance(payload, dict)
                        or not payload.get("pedidos")
                        or (
                            row[5] is not None
                            and payload.get("totalRegistros") != row[5]
                        )
                    )
                )
            ):
                reason = "HTTP_404" if code == 404 else "FORMATO_NAO_CONFIRMADO"
                queue._fail(row, now, code, reason)
            elif payload is not None and code in (200, 404):
                queue.accept(row, payload, datetime.fromtimestamp(now, UTC), http=code)
            else:
                queue._fail(row, now, code, f"HTTP_{code}", split=code == 500)
                if code in (401, 403, 429, 502, 503, 504):
                    break
        except ProbePending as exc:
            # Só motivos internos predefinidos. Nunca colocar texto do fornecedor na fila.
            reason = (
                "RETRY_AFTER"
                if str(exc) == "FARMALIDER_RETRY_AFTER"
                else "LEITURA_NAO_CONFIRMADA"
            )
            queue._fail(row, clock(), None, reason)
            if reason == "RETRY_AFTER":
                break
        except sqlite3.Error:
            raise
        except Exception as exc:
            reason = (
                "TIMEOUT"
                if type(exc).__name__ in ("ReadTimeout", "ConnectTimeout", "Timeout")
                else "LEITURA_NAO_CONFIRMADA"
            )
            queue._fail(row, clock(), None, reason)
    return queue.summary() | {"consultas_rodada": requests}


def tick(path, query, cutoff, execution_id=None, *, production, cooldown=None):
    # Mesma agenda/trava da conciliação no chamador; esta fila não toca a READY.
    receipt = str(uuid4())
    with closing(sqlite3.connect(path)) as db:
        queue = HistoryQueue(db)
        queue.enqueue(query, cutoff)
        with db:
            db.execute(
                "INSERT INTO fila_rodadas(recibo,execucao_n8n,inicio) VALUES(?,?,?)",
                (receipt, execution_id, cutoff.isoformat()),
            )
        with farmalider_client_from_worker(
            production=production, cooldown=cooldown
        ) as farm:
            summary = process(
                queue,
                lambda q, p, t: _read_page(farm, q, p, t),
                reservar_antigas=os.getenv("HUB_FARMA_HISTORY_OLD_QUOTA") == "4",
            )
        summary |= {"recibo": receipt}
        with db:
            db.execute(
                "UPDATE fila_rodadas SET fim=?,resumo=? WHERE recibo=?",
                (datetime.now(UTC).isoformat(), json.dumps(summary), receipt),
            )
        return summary
