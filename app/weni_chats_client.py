"""Leitura dos atendimentos e tags pela API externa oficial do Weni Chats."""

from __future__ import annotations

import logging
import time
from datetime import datetime
from urllib.parse import parse_qsl, urlsplit
from uuid import UUID

import requests

from versioning import CURRENT_VERSION


class WeniChatsError(RuntimeError):
    def __init__(self, message, *, code="WENI_CHATS_CONFIGURACAO", status=None):
        super().__init__(message)
        self.code = code
        self.status = status


class WeniChatsClient:
    def __init__(self, base_url: str, token: str):
        parsed = urlsplit(base_url.strip())
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
        ):
            raise WeniChatsError(
                "Configure WENI_CHATS_API_BASE_URL com a origem HTTPS da API do Chats, sem caminho ou credenciais."
            )
        try:
            UUID(token.strip())
        except (ValueError, AttributeError):
            raise WeniChatsError(
                "Configure WENI_CHATS_API_TOKEN com o token de integração do projeto no Chats; o token de Flows é diferente."
            ) from None
        self.endpoint = base_url.rstrip("/") + "/v2/external/rooms_metrics/"
        self.session = requests.Session()
        self.requests_made = 0
        self.pages_read = 0
        self.session.headers.update(
            {
                "Authorization": "Bearer " + token.strip(),
                "Accept": "application/json",
                "User-Agent": f"NexoFlow/{CURRENT_VERSION}",
            }
        )

    def close(self):
        self.session.close()

    def _next_page(self, reference, filters):
        invalid = WeniChatsError(
            "Paginação do Weni Chats inválida para o endpoint configurado.",
            code="WENI_CHATS_PAGINACAO_INVALIDA",
        )
        if not isinstance(reference, str) or any(
            c in "\\#" or c.isspace() or ord(c) < 32 or ord(c) == 127 for c in reference
        ):
            raise invalid
        endpoint = urlsplit(self.endpoint)
        try:
            page = urlsplit(reference)
            pairs = parse_qsl(
                page.query, keep_blank_values=True, strict_parsing=True, errors="strict"
            )
        except ValueError:
            raise invalid from None
        if (
            page.scheme not in {"", "http", "https"}
            or (page.scheme and not page.netloc)
            or (reference.startswith("//") and not page.netloc)
            or (page.netloc and page.netloc != endpoint.netloc)
            or (page.netloc and page.path != endpoint.path)
            or page.path not in {"", endpoint.path, endpoint.path.lstrip("/")}
        ):
            raise WeniChatsError(
                "Paginação do Weni Chats retornou um destino diferente do endpoint configurado.",
                code="WENI_CHATS_PAGINACAO_DESTINO_DIVERGENTE",
            )
        params = dict(pairs)
        key = "cursor" if "cursor" in params else "page"
        value = params.get(key)
        if (
            len(params) != len(pairs)
            or not value
            or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value)
            or (page.scheme == "http" and key != "cursor")
            or any(k != key and filters.get(k) != v for k, v in pairs)
        ):
            raise invalid
        # O link HTTP que o proxy da Weni anuncia só fornece o cursor.
        # A próxima requisição sempre usa a origem HTTPS e os filtros originais.
        return key, value

    def _page(self, url, params):
        # Do not forward the integration token to a pagination URL/redirect from another origin.
        if (
            urlsplit(url)[:2] != urlsplit(self.endpoint)[:2]
            or urlsplit(url).path != urlsplit(self.endpoint).path
        ):
            raise WeniChatsError(
                "Paginação do Weni Chats retornou um destino diferente do endpoint configurado.",
                code="WENI_CHATS_PAGINACAO_DESTINO_DIVERGENTE",
            )
        for attempt in range(4):
            try:
                self.requests_made += 1
                response = self.session.get(
                    url, params=params, timeout=(10, 60), allow_redirects=False
                )
            except requests.RequestException:
                if attempt == 3:
                    raise WeniChatsError(
                        "Falha de rede na leitura do Weni Chats; nenhuma resposta parcial será aplicada.",
                        code="WENI_CHATS_REDE",
                    ) from None
                time.sleep(2**attempt)
                continue
            status = response.status_code
            if status == 429 or status >= 500:
                if attempt < 3:
                    delay = max(2**attempt, self._retry_after(response))
                    logging.warning(
                        "Weni Chats: HTTP %s; nova tentativa em %.1fs (%s/4).",
                        status,
                        delay,
                        attempt + 1,
                    )
                    time.sleep(delay)
                    continue
            if status != 200:
                raise WeniChatsError(
                    f"Weni Chats respondeu HTTP {status}; confira o acesso do token de integração ao projeto Delivery FarmaLíder.",
                    code="WENI_CHATS_HTTP",
                    status=status,
                )
            try:
                payload = response.json()
            except ValueError:
                raise WeniChatsError(
                    "Resposta JSON inválida do Weni Chats.", code="WENI_CHATS_DADOS_INVALIDOS"
                ) from None
            if not isinstance(payload, dict) or not isinstance(
                payload.get("results"), list
            ):
                raise WeniChatsError(
                    "Resposta do Weni Chats sem a lista paginada results; confira a versão do endpoint.",
                    code="WENI_CHATS_DADOS_INVALIDOS",
                )
            return payload
        raise WeniChatsError("Leitura do Weni Chats incompleta.")

    @staticmethod
    def _retry_after(response):
        try:
            return max(0, float(response.headers.get("Retry-After", "0")))
        except ValueError:
            return 0

    def list_closed_rooms(
        self, *, cutoff: datetime, start: datetime | None = None,
        tag: str | None = None, max_pages: int | None = None,
    ):
        filters = {
            "page_size": "100",
            "is_active": "false",
            "created_on__lte": cutoff.isoformat(),
        }
        if start is not None:
            filters.update(ended_at__gte=start.isoformat(), ended_at__lt=cutoff.isoformat())
        if tag is not None:
            filters["tag_name"] = tag
        self.pages_read = 0
        params = filters
        rooms, seen_pages, seen_rooms = [], set(), set()
        while True:
            if max_pages is not None and self.pages_read >= max_pages:
                raise WeniChatsError(
                    "Limite de páginas da coleta atingido.", code="WENI_CHATS_LIMITE_PAGINAS"
                )
            payload = self._page(self.endpoint, params)
            for room in payload["results"]:
                if (
                    not isinstance(room, dict) or not isinstance(room.get("uuid"), str) or not room["uuid"]
                ):
                    raise WeniChatsError(
                        "Atendimento do Weni Chats sem UUID; leitura incompleta.",
                        code="WENI_CHATS_DADOS_INVALIDOS",
                    )
                if room["uuid"] not in seen_rooms:
                    seen_rooms.add(room["uuid"])
                    rooms.append(room)
            self.pages_read += 1
            logging.info("Weni Chats: página %s; atendimentos acumulados=%s.", self.pages_read, len(rooms))
            if "next" not in payload:
                raise WeniChatsError(
                    "Paginação do Weni Chats sem campo next.", code="WENI_CHATS_PAGINACAO_INVALIDA"
                )
            if payload["next"] is None:
                return rooms
            continuation = self._next_page(payload["next"], filters)
            if continuation in seen_pages:
                raise WeniChatsError(
                    "A paginação do Weni Chats repetiu uma página; a leitura foi interrompida.",
                    code="WENI_CHATS_PAGINACAO_REPETIDA",
                )
            seen_pages.add(continuation)
            key, value = continuation
            params = {**filters, key: value}
