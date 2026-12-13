"""Histórico oficial em homologação: contrato compartilhado e transporte sintético."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from math import ceil

import httpx
from psycopg.types.json import Jsonb

from order_history import (
    HISTORY_EMPTY_MESSAGE,
    HistoryError,
    HistoryQuery,
    digest,
    empty_history_envelope,
    financial_record_digest,
    normalize_order,
    page_envelope,
    preserve_item_positions,
)
from pedido_utils import business_order_datetime


def validate_parameters(segment, parameters, *, reference=None):
    if set(parameters) != {
        "inicio",
        "fim",
        "limite",
        "max_paginas",
        "modo",
        "reiniciar",
        "quantidade_sintetica",
    }:
        raise HistoryError("PARAMETROS_INVALIDOS")
    query = HistoryQuery(
        segment, parameters["inicio"], parameters["fim"], parameters["limite"]
    )
    if (
        type(parameters["max_paginas"]) is not int
        or not 1 <= parameters["max_paginas"] <= 10000
    ):
        raise HistoryError("ORCAMENTO_INVALIDO")
    if (
        type(parameters["quantidade_sintetica"]) is not int
        or not 0 <= parameters["quantidade_sintetica"] <= 1200
    ):
        raise HistoryError("FIXTURE_INVALIDA")
    if (
        parameters["modo"] not in {"historica", "incremental", "reconciliacao"}
        or type(parameters["reiniciar"]) is not bool
    ):
        raise HistoryError("MODO_INVALIDO")
    if parameters["modo"] == "incremental":
        current = business_order_datetime(reference or datetime.now(UTC))
        assert current is not None
        if (
            query.start != (current.date() - timedelta(days=20)).isoformat()
            or query.end != current.date().isoformat()
        ):
            raise HistoryError("INCREMENTAL_USA_HOJE_MENOS_20_DIAS")
    return query


class SyntheticHistorySource:
    """Mock HTTP em memória; não há token comercial nem endereço externo."""

    def __init__(self, count):
        self.count = count

    def get_pedidos_history(self, query, page):
        # Um transporte simulado verifica o contrato HTTP realmente serializado.

        def handle(request):
            params = request.url.params
            if (
                request.method != "GET"
                or request.url.path != f"/api/Delivery/pedidos/{query.segment.lower()}"
                or params["token"] != "fixture+/&=?%"
                or params["dataInicio"] != query.start
                or params["dataFim"] != query.api_end
            ):
                return httpx.Response(400)
            if not self.count:
                return httpx.Response(404, json=HISTORY_EMPTY_MESSAGE)
            first = (int(params["pagina"]) - 1) * int(params["limite"])
            rows = []
            for n in range(first, min(self.count, first + query.limit)):
                oid = n + 1
                rows.append(
                    {
                        "capa": {
                            "id": oid,
                            "codCliente": 10,
                            "segmento": query.segment,
                            "emissao": query.start_at.isoformat(),
                            "status": 2,
                            "formaPagamento": 5,
                            "frete": 0,
                        },
                        "itens": [
                            {
                                "id": f"fixture-{oid}",
                                "codPedido": oid,
                                "codProduto": 8,
                                "descricao": "Produto sintético",
                                "quantidade": 1,
                                "valor": 80,
                                "total": 80,
                                "desconto": 0,
                            }
                        ],
                    }
                )
            return httpx.Response(
                200,
                json={
                    "pagina": page,
                    "limite": query.limit,
                    "totalRegistros": self.count,
                    "totalPaginas": (self.count + query.limit - 1) // query.limit,
                    "pedidos": rows,
                },
            )

        with httpx.Client(
            transport=httpx.MockTransport(handle), follow_redirects=False
        ) as client:
            response = client.get(
                f"https://fixture.invalid/api/Delivery/pedidos/{query.segment.lower()}",
                params={
                    "dataInicio": query.start,
                    "dataFim": query.api_end,
                    "pagina": page,
                    "limite": query.limit,
                    "token": "fixture+/&=?%",
                },
            )
            empty = empty_history_envelope(
                response.status_code, response.text, page, query.limit
            )
            if empty is not None:
                return empty
            response.raise_for_status()
            return response.json()


class PgHistory:
    def __init__(self, store, task):
        self.store, self.task = store, task
        self.segment = task["segmento"]
        self.base_generation = None

    def generation(self, query):
        # A troca de dono do lease preserva a tarefa. Uma tarefa distinta
        # nunca pode avançar ou reiniciar este cursor durante a espera.
        return digest([query.key, str(self.task["id"])])

    def _inherit(self, db, query):
        """Só uma tarefa já encerrada antes do pedido pode fornecer uma base."""
        prior = db.execute(
            """SELECT t.id,t.estado,t.atualizada_em,t.parametros,
                      c.resultado->>'geracao' AS geracao
               FROM hub.checkpoints c JOIN hub.tarefas t
                 ON t.segmento=c.segmento AND t.id=c.tarefa_id
               WHERE c.segmento=%s AND c.etapa=0 AND t.tipo='historico'
                 AND c.resultado->>'janela'=%s AND t.id<>%s
               ORDER BY t.criada_em DESC,t.id DESC LIMIT 1""",
            (self.segment, query.key, self.task["id"]),
        ).fetchone()
        if (
            not prior
            or prior["estado"] not in ("concluida", "parcial")
            or prior["atualizada_em"] > self.task["criada_em"]
            or prior["parametros"]["quantidade_sintetica"]
            != self.task["parametros"]["quantidade_sintetica"]
        ):
            return
        # A carga que esgotou seu orçamento pode ser continuada por nova chave.
        # Copiar também os vínculos de página zero mantém pendências sem baixa.
        previous = prior["geracao"]
        if previous != digest([query.key, str(prior["id"])]):
            # Sem prova da origem do cursor legado, consultar desde a página 1.
            db.execute(
                """INSERT INTO hub.historico_recebidos(segmento,janela,pedido_id,pagina)
                   SELECT r.segmento,%s,r.pedido_id,0 FROM hub.historico_recebidos r
                   JOIN hub.historico_pendencias p USING (segmento,pedido_id)
                   WHERE r.segmento=%s AND r.janela=%s""",
                (self.generation(query), self.segment, query.key),
            )
            return
        self.base_generation = previous
        current = self.generation(query)
        db.execute(
            """UPDATE hub.historico_janelas j
               SET proxima_pagina=p.proxima_pagina,total=p.total,paginas=p.paginas,
                   estado=p.estado,motivo=p.motivo
               FROM hub.historico_janelas p
               WHERE j.segmento=%s AND j.chave=%s AND p.segmento=j.segmento AND p.chave=%s""",
            (self.segment, current, previous),
        )
        db.execute(
            """INSERT INTO hub.historico_recebidos(segmento,janela,pedido_id,pagina)
               SELECT segmento,%s,pedido_id,pagina FROM hub.historico_recebidos
               WHERE segmento=%s AND janela=%s""",
            (current, self.segment, previous),
        )

    def begin(self, query, restart=False):
        if query.segment != self.segment:
            raise HistoryError("SEGMENTO_DIVERGENTE")
        with self.store.connect() as db:
            self.store.fenced(db, self.task)
            inserted = db.execute(
                """INSERT INTO hub.historico_janelas(segmento,chave,inicio,fim,limite) VALUES(%s,%s,%s,%s,%s)
                          ON CONFLICT DO NOTHING""",
                (
                    self.segment,
                    self.generation(query),
                    query.start,
                    query.end,
                    query.limit,
                ),
            ).rowcount
            if inserted:
                self._inherit(db, query)
            if restart:
                self._reset(db, query)
            return self.state(db, query)

    def _reset(self, db, query):
        # Página zero preserva a origem de uma pendência sem contá-la como
        # recebimento da nova extração. Só uma resposta do ID permite a baixa.
        db.execute(
            """DELETE FROM hub.historico_recebidos r WHERE segmento=%s AND janela=%s
               AND NOT EXISTS (SELECT 1 FROM hub.historico_pendencias p
                 WHERE p.segmento=r.segmento AND p.pedido_id=r.pedido_id)""",
            (self.segment, self.generation(query)),
        )
        db.execute(
            "UPDATE hub.historico_recebidos SET pagina=0 WHERE segmento=%s AND janela=%s",
            (self.segment, self.generation(query)),
        )
        db.execute(
            "UPDATE hub.historico_janelas SET proxima_pagina=1,total=NULL,paginas=NULL,estado='incompleta',motivo='' WHERE segmento=%s AND chave=%s",
            (self.segment, self.generation(query)),
        )

    def state(self, db, query):
        row = db.execute(
            "SELECT * FROM hub.historico_janelas WHERE segmento=%s AND chave=%s",
            (self.segment, self.generation(query)),
        ).fetchone()
        if row is None:
            raise HistoryError("JANELA_AUSENTE")
        count = db.execute(
            "SELECT count(*) AS n FROM hub.historico_recebidos WHERE segmento=%s AND janela=%s AND pagina>0",
            (self.segment, self.generation(query)),
        ).fetchone()
        assert count is not None
        return {
            "next_page": row["proxima_pagina"],
            "total": row["total"],
            "pages": row["paginas"],
            "status": row["estado"],
            "received": count["n"],
        }

    def commit_page(self, query, page, payload, *, now, mode, step, restart=False):
        rows, total, pages = page_envelope(payload, query, page)
        generation = self.generation(query)
        affected = set()
        with self.store.connect() as db:
            self.store.fenced(db, self.task)
            if restart:
                if page != 1 or step != 1:
                    raise HistoryError("CURSOR_CONCORRENTE")
                self._reset(db, query)
            state = self.state(db, query)
            if state["next_page"] != page or state["status"] == "extraida":
                raise HistoryError("CURSOR_CONCORRENTE")
            if state["total"] is not None and (total, pages) != (
                state["total"],
                state["pages"],
            ):
                raise HistoryError("TOTAL_INSTAVEL_RECONCILIAR")
            for raw in rows:
                record = normalize_order(raw, self.segment, now)
                if record["date"] and not query.contains(record["date"]):
                    raise HistoryError("EMISSAO_FORA_DA_FAIXA")
                if db.execute(
                    "SELECT 1 FROM hub.historico_recebidos WHERE segmento=%s AND janela=%s AND pedido_id=%s AND pagina>0",
                    (self.segment, generation, record["id"]),
                ).fetchone():
                    raise HistoryError("PAGINA_REPETIDA_RECONCILIAR")
                self.upsert(db, record, now=now, mode=mode)
                if record["owner"]:
                    affected.add(record["owner"])
                db.execute(
                    """INSERT INTO hub.historico_recebidos VALUES(%s,%s,%s,%s)
                       ON CONFLICT(segmento,janela,pedido_id) DO UPDATE SET pagina=EXCLUDED.pagina""",
                    (self.segment, generation, record["id"], page),
                )
            count = self.state(db, query)["received"]
            if count > total or (page >= pages and count != total):
                raise HistoryError("TOTAL_IDS_DIVERGENTE_RECONCILIAR")
            status = "extraida" if page >= pages else "incompleta"
            db.execute(
                "UPDATE hub.historico_janelas SET proxima_pagina=%s,total=%s,paginas=%s,estado=%s,motivo='',atualizada_em=clock_timestamp() WHERE segmento=%s AND chave=%s",
                (page + 1, total, pages, status, self.segment, generation),
            )
            if affected:
                owners = sorted(affected)
                db.execute(
                    "DELETE FROM hub.historico_ltv WHERE segmento=%s AND cliente_id=ANY(%s)",
                    (self.segment, owners),
                )
                db.execute(
                    """INSERT INTO hub.historico_ltv(segmento,cliente_id,valor_centavos,compras,primeira,ultima)
                    SELECT segmento,cliente_id,sum((registro->>'revenue_cents')::bigint),count(*)::integer,min(registro->>'date'),max(registro->>'date')
                    FROM hub.historico_pedidos WHERE segmento=%s AND cliente_id=ANY(%s) AND registro->>'state'='valido'
                    GROUP BY segmento,cliente_id ORDER BY cliente_id""",
                    (self.segment, owners),
                )
            result = self.state(db, query)
            db.execute(
                "INSERT INTO hub.checkpoints(segmento,tarefa_id,etapa,resultado) VALUES(%s,%s,%s,%s)",
                (
                    self.segment,
                    self.task["id"],
                    step,
                    Jsonb(dict(result, geracao=generation, pagina=page)),
                ),
            )
            db.execute(
                "UPDATE hub.tarefas SET lease_ate=clock_timestamp()+%s*interval '1 second' WHERE id=%s",
                (self.store.settings.lease_seconds, self.task["id"]),
            )
            db.execute(
                "UPDATE hub.coordenacao SET lease_ate=(SELECT lease_ate FROM hub.tarefas WHERE id=%s) WHERE segmento=%s AND dono=%s",
                (self.task["id"], self.segment, self.task["dono"]),
            )
            self.store.audit(db, self.task, "PAGINA_HISTORICA_CONFIRMADA")
            db.execute(
                """INSERT INTO hub.cobertura(segmento,fonte,contrato,inicio,fim,estado)
                VALUES(%s,'FARMALIDER_PEDIDOS_PAGINADOS','envelope-v1-limites-nao-homologados',%s,%s,'incompleta') ON CONFLICT DO NOTHING""",
                (self.segment, query.start_at, query.end_at),
            )
            return result

    def upsert(self, db, record, *, now, mode):
        found = db.execute(
            "SELECT cliente_id,registro FROM hub.historico_pedidos WHERE segmento=%s AND pedido_id=%s",
            (self.segment, record["id"]),
        ).fetchone()
        old = found["registro"] if found else None
        record = preserve_item_positions(old, record)
        reason = (
            record["reason"]
            if record["state"] == "pendente" or (old and record["state"] == "ignorado")
            else ""
        )
        if old and old["date"] and record["date"] and old["date"] != record["date"]:
            reason = "EMISSAO_CONFLITANTE"
        if (
            old
            and found
            and (old["owner"] != record["owner"] or found["cliente_id"] != old["owner"])
        ):
            # O normalizador já verificou o ID, o segmento e a evidência oficial.
            # Só o marcador sem titular pode receber seu primeiro vínculo.
            missing = (
                not old["owner"]
                and not found["cliente_id"]
                and old["state"] == "pendente"
                and old["reason"] == "CLIENTE_OFICIAL_AUSENTE"
            )
            if not missing:
                reason = "CLIENTE_OFICIAL_CONFLITANTE"
        current = business_order_datetime(now)
        prior = business_order_datetime(old["date"]) if old else None
        if (
            old
            and prior
            and current
            and (current.date() - prior.date()).days > 20
            and mode != "reconciliacao"
            and not reason
        ):
            if financial_record_digest(old) != financial_record_digest(record):
                reason = "FECHAMENTO_ANTIGO_REQUER_RECONCILIACAO"
        if reason:
            db.execute(
                "INSERT INTO hub.historico_pendencias VALUES(%s,%s,%s) ON CONFLICT(segmento,pedido_id) DO UPDATE SET motivo=EXCLUDED.motivo",
                (self.segment, record["id"], reason),
            )
            if old:
                return
        else:
            # O vínculo desta geração será substituído pelo recebimento da
            # página. Nenhuma tarefa apaga os recibos das outras gerações.
            db.execute(
                "DELETE FROM hub.historico_pendencias WHERE segmento=%s AND pedido_id=%s",
                (self.segment, record["id"]),
            )
        if old and digest(old) == digest(record):
            db.execute(
                "UPDATE hub.historico_pedidos SET atualizado_em=clock_timestamp() WHERE segmento=%s AND pedido_id=%s",
                (self.segment, record["id"]),
            )
            return
        if old:
            db.execute(
                "INSERT INTO hub.historico_revisoes(segmento,pedido_id,anterior,atual,modo,tarefa_id) VALUES(%s,%s,%s,%s,%s,%s)",
                (
                    self.segment,
                    record["id"],
                    digest(old),
                    digest(record),
                    mode,
                    self.task["id"],
                ),
            )
        db.execute(
            """INSERT INTO hub.historico_pedidos(segmento,pedido_id,cliente_id,registro) VALUES(%s,%s,%s,%s)
            ON CONFLICT(segmento,pedido_id) DO UPDATE SET cliente_id=EXCLUDED.cliente_id,
            registro=EXCLUDED.registro,atualizado_em=clock_timestamp()""",
            (self.segment, record["id"], record["owner"], Jsonb(record)),
        )

    def window_totals(self, query):
        """Apura somente os IDs recebidos nesta janela, inclusive em retomadas."""
        with self.store.connect() as db:
            result = db.execute(
                """SELECT
                   coalesce(sum((p.registro->>'revenue_cents')::bigint)
                       FILTER (WHERE p.registro->>'state'='valido'),0)::bigint AS faturamento_centavos,
                   count(*) FILTER (WHERE p.registro->>'state'='valido') AS pedidos_validos,
                   count(DISTINCT p.cliente_id) FILTER (WHERE p.registro->>'state'='valido') AS clientes_oficiais,
                   count(f.pedido_id) AS pendencias,
                   count(*) FILTER (WHERE p.registro->'warnings' @> '[{"reason":"FRETE_DIVERGENTE"}]'::jsonb) AS avisos_frete
                   FROM hub.historico_recebidos r
                   LEFT JOIN hub.historico_pendencias f USING (segmento,pedido_id)
                   LEFT JOIN hub.historico_pedidos p
                     ON p.segmento=r.segmento AND p.pedido_id=r.pedido_id AND r.pagina>0
                   WHERE r.segmento=%s AND r.janela=%s""",
                (self.segment, self.generation(query)),
            ).fetchone()
            assert result is not None
            return result

    def totals(self):
        with self.store.connect() as db:
            row = db.execute(
                "SELECT coalesce(sum(valor_centavos),0) AS cents,coalesce(sum(compras),0) AS orders,count(*) AS clients FROM hub.historico_ltv WHERE segmento=%s",
                (self.segment,),
            ).fetchone()
            pending = db.execute(
                "SELECT count(*) AS n FROM hub.historico_pendencias WHERE segmento=%s",
                (self.segment,),
            ).fetchone()
            warnings = db.execute(
                """SELECT count(*) AS n FROM hub.historico_pedidos WHERE segmento=%s
                   AND registro->'warnings' @> '[{"reason":"FRETE_DIVERGENTE"}]'::jsonb""",
                (self.segment,),
            ).fetchone()
            assert row is not None and pending is not None and warnings is not None
            return {
                "faturamento_centavos": int(row["cents"]),
                "pedidos_validos": int(row["orders"]),
                "clientes_oficiais": row["clients"],
                "pendencias": pending["n"],
                "avisos_frete": warnings["n"],
            }


class HistoryReadTemporary(ConnectionError):
    def __init__(self, retry_after: int):
        super().__init__("FONTE_INDISPONIVEL")
        self.retry_after = retry_after


def _retry_seconds(response: httpx.Response) -> int:
    raw = response.headers.get("Retry-After", "").strip()
    if not raw:
        return 60 if response.status_code == 429 else 0
    if raw.isascii() and raw.isdecimal():
        seconds = int(raw)
    else:
        try:
            when = parsedate_to_datetime(raw)
            seconds = ceil((when - datetime.now(UTC)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return 60
    if seconds > 2**31 - 1:
        raise ValueError("ESPERA_FORA_DO_INTERVALO")
    return max(0, seconds)


def run_history(store, task, *, source=None, interrupt_after=None):
    parameters = task["parametros"]
    query = validate_parameters(
        task["segmento"], parameters, reference=task["criada_em"]
    )
    history = PgHistory(store, task)
    saved = store.checkpoints(task)
    if saved and saved.get(0, {}).get("janela") != query.key:
        raise HistoryError("CONTRATO_CALENDARIO_ALTERADO_CRIAR_NOVA_TAREFA")
    generation = history.generation(query)
    if saved and saved[0].get("geracao") != generation:
        raise HistoryError("GERACAO_NAO_COMPROVADA_CRIAR_NOVA_TAREFA")
    state = history.begin(query)
    # A primeira página substitui o cursor anterior no mesmo commit que os
    # pedidos, o LTV e o checkpoint. Falha na leitura conserva a última janela.
    if not saved:
        restart = parameters["reiniciar"] or (
            state["status"] == "extraida"
            and (
                parameters["modo"] != "reconciliacao"
                or bool(history.window_totals(query)["pendencias"])
            )
        )
        store.checkpoint(
            task,
            0,
            dict(
                state,
                janela=query.key,
                geracao=generation,
                reiniciar=restart,
                geracao_base=history.base_generation,
            ),
        )
    else:
        last = saved[max(saved)]
        first_page = 1 if saved[0]["reiniciar"] else saved[0]["next_page"]
        if (
            set(saved) != set(range(len(saved)))
            or any(step.get("geracao") != generation for step in saved.values())
            or any(
                receipt.get("pagina") != first_page + step - 1
                for step, receipt in saved.items()
                if step
            )
            or any(last.get(key) != value for key, value in state.items())
        ):
            raise HistoryError("RECIBO_DIVERGENTE_DA_GERACAO")
        restart = bool(saved[0].get("reiniciar")) and len(saved) == 1
    source = source or SyntheticHistorySource(parameters["quantidade_sintetica"])
    processed = len([s for s in saved if s > 0])
    while (restart or state["status"] != "extraida") and processed < parameters[
        "max_paginas"
    ]:
        page = 1 if restart else state["next_page"]
        # Apenas falhas transitórias do GET. A fila já limita tentativas e
        # libera o segmento durante a espera. Não repetir erros de persistência.
        try:
            payload = source.get_pedidos_history(query, page)
        except (
            httpx.NetworkError,
            httpx.TimeoutException,
            httpx.RemoteProtocolError,
            TimeoutError,
            ConnectionError,
            httpx.HTTPStatusError,
        ) as exc:
            wait = 0
            if isinstance(exc, httpx.HTTPStatusError):
                code = exc.response.status_code
                if code not in (408, 429) and not 500 <= code <= 599:
                    raise
                wait = _retry_seconds(exc.response)
            raise HistoryReadTemporary(wait) from None
        state = history.commit_page(
            query,
            page,
            payload,
            now=datetime.now(UTC).isoformat(),
            mode=parameters["modo"],
            step=processed + 1,
            restart=restart,
        )
        restart = False
        processed += 1
        if interrupt_after == processed:
            raise SystemExit(75)
    result = dict(
        state,
        **history.window_totals(query),
        geracao=generation,
        paginas_confirmadas=processed,
        saldo_segmento=history.totals(),
        sintetico=True,
        externas_gravacoes=0,
        calendario="LIMITES_API_NAO_HOMOLOGADOS",
    )
    store.finish(
        task,
        "parcial"
        if state["status"] != "extraida" or result["pendencias"]
        else "concluida",
        result=result,
    )
