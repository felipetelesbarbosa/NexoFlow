"""Diagnóstico FARMA somente leitura; nenhum dado pessoal sai do processo."""

from __future__ import annotations

import os
import re
from contextlib import contextmanager
from time import monotonic

import requests
from urllib3.exceptions import HTTPError as StreamHTTPError

from order_history import HistoryQuery, page_envelope

from .real_read_transport import (
    ProbePending,
    ReadOnlySession,
    private_token,
    require_scope,
)

EXTERNAL = "https://api.farmalider.net.br:3200/farmalider"
PREFIX = "/farmalider/api/Delivery/"


def inspect_sources(client, start, end, *, limit=10, directory=False):
    """Amostra delimitada; não representa cobertura histórica integral."""
    result = {
        "segmento": "FARMA",
        "periodo": [start, end],
        "escritas": 0,
        "publicacoes": 0,
        "fontes": {},
    }
    sources = result["fontes"]
    query = HistoryQuery("FARMA", start, end, limit)
    rows, total, pages = page_envelope(client.get_pedidos_history(query, 1), query, 1)
    if any(str(row["capa"].get("segmento", "")).upper() != "FARMA" for row in rows):
        raise ValueError("HISTORICO_SEGMENTO_DIVERGENTE")
    sources["historico"] = {
        "estado": "amostra_validada",
        "linhas": len(rows),
        "total_informado": total,
        "paginas_informadas": pages,
        "cobertura_integral": False,
    }
    if rows:
        expected = rows[0]["capa"]["id"]
        order = client.get_pedido(expected)
        if not isinstance(order, dict) or not isinstance(order.get("capa"), dict):
            raise ValueError("PEDIDO_INDISPONIVEL")
        if (
            order.get("_nexoflow_invalid_segment")
            or str(order["capa"].get("segmento", "")).upper() != "FARMA"
            or str(order["capa"].get("id")) != str(expected)
        ):
            raise ValueError("PEDIDO_SEGMENTO_OU_ID_DIVERGENTE")
        items = order.get("itens")
        if not isinstance(items, list):
            raise ValueError("ITENS_INDISPONIVEIS")
        if any(
            not isinstance(item, dict) or str(item.get("codPedido")) != str(expected)
            for item in items
        ):
            raise ValueError("ITENS_PEDIDO_DIVERGENTE")
        sources["pedido"] = {"estado": "amostra_validada"}
        sources["itens"] = {
            "estado": "amostra_validada" if items else "pendente_sem_itens_na_amostra",
            "linhas": len(items),
        }
    else:
        for source in ("pedido", "itens"):
            sources[source] = {"estado": "pendente_sem_pedido_na_amostra"}
    # Esta rota não é paginada. Exige habilitação explícita e orçamento de
    # memória/tempo verificado pelo operador antes do primeiro ensaio.
    sources["cadastros"] = {"estado": "pendente_validacao_diretorio"}
    if directory:
        from farmalider_customers import CustomerDirectory

        directory_data = client.get_clientes_segmento("FARMA")
        if not isinstance(directory_data, list):
            raise ValueError("DIRETORIO_INVALIDO")
        valid = CustomerDirectory(directory_data, segment="FARMA")
        if not directory_data or not valid.by_id:
            raise ValueError("DIRETORIO_SEM_CADASTRO_VALIDADO")
        sources["cadastros"] = {
            "estado": "parcial"
            if valid.skipped or valid.conflicted_ids
            else "amostra_validada",
            "recebidos": len(directory_data),
            "cadastros_validos": len(valid.by_id),
            "descartados": valid.skipped,
            "conflitos": len(valid.conflicted_ids),
            "segmento_evidencia": "rota_FARMA_e_validacao_compartilhada",
        }
    result.update(
        estado="amostra_validada"
        if all(s["estado"] == "amostra_validada" for s in sources.values())
        else "parcial",
        fonte="FarmaliderClient",
        sintetico=False,
        cobertura_integral=False,
    )
    return result


class _DirectoryReader:
    """Leitura limitada após a confirmação do destino HTTPS."""

    MAX_BYTES = 256 * 1024 * 1024

    def __init__(self, raw, deadline):
        self.raw = raw
        self.deadline = deadline
        self.size = 0

    def read(self, size):
        if size == 0:
            return b""
        if monotonic() >= self.deadline:
            raise ProbePending("LIMITE_DE_TEMPO_DO_CADASTRO")
        data = self.raw.read(min(size, 64 * 1024), decode_content=True)
        self.size += len(data)
        if self.size > self.MAX_BYTES:
            raise ProbePending("LIMITE_DE_BYTES_DO_CADASTRO")
        return data


def _directory_items(response, deadline):
    import ijson

    events = ijson.parse(_DirectoryReader(response.raw, deadline), use_float=True)
    try:
        if next(events, None) != ("", "start_array", None):
            raise ProbePending("FORMATO_DO_CADASTRO_OFICIAL")
        yield from ijson.items(events, "item")
    except ijson.JSONError:
        raise ProbePending("CADASTRO_OFICIAL_INCOMPLETO") from None


@contextmanager
def farmalider_client_from_worker(*, production=False, cooldown=None, hybrid=False, deadline=None):
    """Reutiliza cliente Windows, fixando a rota externa sem fallback corporativo."""
    require_scope(production=production)
    token = private_token("HUB_FARMALIDER_TOKEN_FILE")
    from farmalider_client import FarmaliderClient

    class SourceSession(ReadOnlySession):
        def send(self, request, **kwargs):
            if cooldown:
                cooldown()
            response = super().send(request, **kwargs)
            if cooldown and response.status_code == 429:
                try:
                    cooldown(response.headers.get("Retry-After", ""))
                finally:
                    response.close()
            return response

    class FarmaliderExternal(FarmaliderClient):
        def _new_session(self):
            session = SourceSession(
                host="api.farmalider.net.br",
                port=3200,
                path_allowed=lambda p: (
                    p in {PREFIX + "clientes/FARMA", PREFIX + "pedidos/farma"}
                    or re.fullmatch(re.escape(PREFIX) + r"pedido/[0-9]{1,10}", p)
                    is not None
                    or (hybrid and re.fullmatch(re.escape(PREFIX) + r"cliente/cpf/[0-9]{11}", p) is not None)
                ),
                proxy_var="HUB_SOURCE_PROXY_URL",
                proxy_expected="http://farma-fontes-egress:3128",
                stream_path=PREFIX + "clientes/FARMA",
            )
            if deadline is not None:
                session.deadline = min(session.deadline, deadline)
            session.headers.update({"Accept": "application/json"})
            return session

        def iter_clientes_segmento(self, segmento):
            if segmento != "FARMA":
                raise ProbePending("ESCOPO_FARMA_HML_OBRIGATORIO")
            session = self._get_session()
            url = EXTERNAL + self._delivery_path("clientes/FARMA")
            # Uma tentativa com limite e pausa durável em 429 no SourceSession.
            started = monotonic()
            status = None
            network_error = False
            try:
                with session.get(
                    url,
                    params={"token": self.token},
                    timeout=(30, 120),
                    stream=True,
                    allow_redirects=False,
                ) as response:
                    status = response.status_code
                    if status != 200:
                        error = ProbePending("CADASTRO_OFICIAL_INDISPONIVEL")
                        error.http = status
                        raise error
                    body_deadline = monotonic() + 360
                    if deadline is not None:
                        body_deadline = min(body_deadline, deadline)
                    yield from _directory_items(response, body_deadline)
            except (requests.RequestException, StreamHTTPError, TimeoutError):
                network_error = True
                reason = (
                    "CADASTRO_OFICIAL_SEM_RESPOSTA" if status is None
                    else "CADASTRO_OFICIAL_LEITURA_INTERROMPIDA"
                )
                error = ProbePending(reason)
                error.http = status
                raise error from None
            finally:
                if status is not None or network_error:
                    self._record_request(
                        monotonic() - started,
                        status_code=status,
                        network_error=network_error,
                        endpoint_label="clientes/segmento",
                    )

        def read_latest_for_hybrid(self, cpf):
            if not hybrid:
                raise ProbePending("CONSULTA_FORA_ESCOPO_LEITURA")
            # O endpoint bruto evita o cache global de últimos pedidos e a
            # auditoria nominal do CLI Windows. A identidade é conferida pelo chamador.
            return self._request_json(
                self._delivery_path(f"cliente/cpf/{cpf}"),
                allow_not_found=True,
                allow_customer_list=True,
            )

        def _request_route(self, path):
            return EXTERNAL + path, {}

        def _refresh_network_route(self, *, reason, attempt=1):
            return False

    client = FarmaliderExternal(token)
    try:
        if (
            not isinstance(client, FarmaliderExternal)
            or client.base_url != EXTERNAL
            or client.customer_segment != "FARMA"
        ):
            raise ValueError("ROTA_EXTERNA_FARMA_OBRIGATORIA")
        yield client
    finally:
        client.close()


def run_from_worker(start, end, *, directory=None):
    with farmalider_client_from_worker() as client:
        return inspect_sources(
            client,
            start,
            end,
            directory=(
                os.environ.get("HUB_FARMALIDER_DIRECTORY_PROBE") == "true"
                if directory is None
                else directory
            ),
        )
