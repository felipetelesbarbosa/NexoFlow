from __future__ import annotations

import hashlib
import logging
import re
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit

import requests

from ad_attribution import AD_CLEARABLE_FIELDS
from config import (
    MAX_RETRIES,
    PAGE_LIMIT,
    WENI_CONNECT_TIMEOUT_SECONDS,
    WENI_CONTACT_ACTIONS_API_URL,
    WENI_CONTACTS_API_URL,
    WENI_EVENTS_API_URL,
    WENI_FIELDS_API_URL,
    WENI_GROUPS_API_URL,
    WENI_MESSAGES_API_URL,
    WENI_PROGRESS_BATCH_SIZE,
    WENI_PROGRESS_INTERVAL_SECONDS,
    WENI_READ_TIMEOUT_SECONDS,
)
from network_diagnostics import classify_network_failure
from proxy_config import refresh_network_route
from task_progress import TaskProgress
from versioning import CURRENT_VERSION


class WeniError(RuntimeError):
    """Controlled user-facing messages, without raw HTTP exception text."""

    def __init__(
        self, message: str, *, status_code: int | None = None, validation=None
    ):
        super().__init__(message)
        self.status_code = status_code
        self.validation = validation or {}


class WeniUncertainWrite(WeniError):
    """A resposta de transporte não comprova o resultado do POST."""


class WeniConfirmationPending(WeniError):
    """A Weni não comprovou o estado solicitado para o contato."""


class WeniGroupNotVisible(WeniConfirmationPending):
    """O grupo ainda não consta na lista válida do contato após o POST."""


def pending_contact_changes(contact, uuid, *, fields=None, action=None, group=None):
    """Retorna o que falta. Um estado ambíguo nunca autoriza repetição."""
    if (
        not isinstance(contact, dict)
        or contact.get("uuid") != uuid
        or contact.get("deleted")
    ):
        raise WeniConfirmationPending(
            "Contato ausente ou divergente na releitura da Weni."
        )
    if fields is not None:
        from weni_update import _same_value

        saved = contact.get("fields")
        if not isinstance(saved, dict) or any(
            key not in saved or isinstance(saved[key], (dict, list)) for key in fields
        ):
            raise WeniConfirmationPending(
                "Campos ausentes ou inválidos na releitura da Weni."
            )
        return {
            key: value
            for key, value in fields.items()
            if not _same_value(key, saved[key], value)
        }
    groups = contact.get("groups")
    if not isinstance(groups, list) or any(
        not isinstance(item, dict)
        or not isinstance(item.get("uuid"), str)
        or not item["uuid"].strip()
        for item in groups
    ):
        raise WeniConfirmationPending(
            "Grupos ausentes ou inválidos na releitura da Weni."
        )
    ids = [item["uuid"] for item in groups]
    if len(ids) != len(set(ids)):
        raise WeniConfirmationPending("Grupos ambíguos na releitura da Weni.")
    return (group in ids) != (action == "add")


class WeniClient:
    def __init__(self, token: str, *, retry_mutations: bool = True) -> None:
        self._profile_verified = False
        self.retry_mutations = retry_mutations
        self._http_metrics: dict[str, float] = {}
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Authorization": f"Token {token}",
                "Accept": "application/json",
                "User-Agent": f"GrupoLider-NexoFlow/{CURRENT_VERSION}",
            }
        )

    def close(self) -> None:
        self.session.close()

    def metrics_snapshot(self) -> dict[str, float]:
        return dict(self._http_metrics)

    def _http_request(self, method, url, **kwargs):
        """Conta tentativas HTTP reais, sem guardar URL, corpo ou identificadores."""
        counts = self._http_metrics
        key = method.upper()
        counts[key] = counts.get(key, 0) + 1
        started = time.monotonic()
        try:
            response = self.session.request(method, url, **kwargs)
            status = "HTTP_" + str(response.status_code)
            counts[status] = counts.get(status, 0) + 1
            return response
        except requests.RequestException:
            counts["network_errors"] = counts.get("network_errors", 0) + 1
            raise
        finally:
            counts["seconds"] = counts.get("seconds", 0) + time.monotonic() - started

    @staticmethod
    def format_datetime(dt: datetime) -> str:
        return (
            dt.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        )

    @staticmethod
    def _validation_summary(response, body, *, sensitive_values=()):
        try:
            data = response.json()
        except ValueError:
            return {"reason": "RESPOSTA_NAO_JSON", "fields": []}
        text = str(data).lower()
        categories = (
            ("urn belongs to another contact", "TELEFONE_JA_CADASTRADO"),
            ("invalid contact field key", "CAMPO_INEXISTENTE"),
            ("disallowed", "CAMPO_SEM_PERMISSAO"),
            ("invalid urn", "TELEFONE_OU_URN_INVALIDO"),
            ("max_length", "TAMANHO_EXCEDIDO"),
            ("no more than", "TAMANHO_EXCEDIDO"),
        )
        reason = next(
            (code for pattern, code in categories if pattern in text),
            "VALIDACAO_REJEITADA",
        )
        submitted = set((body or {}).get("fields", {}))
        affected = sorted(key for key in submitted if key in text)
        if isinstance(data, dict):
            affected += [key for key in ("name", "urns", "fields") if key in data]
        # A auditoria privada precisa distinguir uma validação global de campo.
        # Não imprimir corpo bruto nem valores pessoais no terminal.
        secrets = list(sensitive_values)

        def collect(value):
            if isinstance(value, dict):
                for child in value.values():
                    collect(child)
            elif isinstance(value, list):
                for child in value:
                    collect(child)
            elif isinstance(value, str) and len(value.strip()) >= 4:
                secrets.append(value.strip())

        collect(body or {})
        name = str((body or {}).get("name") or "")
        secrets.extend(word for word in name.split() if len(word) >= 3)
        messages = []

        def extract(value):
            if isinstance(value, str):
                value = value[:4000]
                for secret in sorted(set(secrets), key=len, reverse=True):
                    if secret:
                        value = re.sub(
                            re.escape(secret), "[oculto]", value, flags=re.IGNORECASE
                        )
                value = re.sub(r"https?://\S+|[\w.+-]+@[\w.-]+\.\w+", "[oculto]", value)
                value = re.sub(
                    r"\b(?:Token|Bearer)\s+\S+", "[oculto]", value, flags=re.IGNORECASE
                )
                value = re.sub(r"\d[\d .()+/-]{3,}\d", "[oculto]", value)
                messages.append(" ".join(value.split())[:240])
            elif isinstance(value, list):
                for child in value[:8]:
                    extract(child)
            elif isinstance(value, dict):
                for child in list(value.values())[:12]:
                    extract(child)

        if isinstance(data, (dict, list)):
            extract(data)
        request_id = response.headers.get("X-Request-ID", "")
        if not re.fullmatch(r"[a-fA-F0-9-]{16,64}", request_id):
            request_id = ""
        return {
            "reason": reason,
            "fields": sorted(set(affected)),
            "messages": messages[:12],
            "response_sha256": hashlib.sha256(response.content).hexdigest(),
            "request_id": request_id,
        }

    def _request_json(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        from runtime_profile import segment

        if (
            segment() == "PET"
            and not self._profile_verified
            and not url.endswith("/org.json")
        ):
            org = self._request_json("GET", "https://flows.weni.ai/api/v2/org.json")
            if not isinstance(org, dict) or org.get("name") != "Delivery Pets Líder":
                raise WeniError("Token não pertence ao projeto Delivery Pets Líder.")
            self._profile_verified = True
        last_error = "erro desconhecido"
        last_status = None
        last_phase = "indeterminada"
        operation = f"{method.upper()} {urlsplit(url).path or '/'}"
        # Um timeout pode ocorrer depois da escrita. Só a operação de contato
        # conhece o alvo e pode decidir sobre outro POST após uma releitura.
        max_attempts = MAX_RETRIES if method.upper() == "GET" else 1
        error_class = WeniError

        for attempt in range(1, max_attempts + 1):
            if attempt > 1:
                self._http_metrics["retries"] = self._http_metrics.get("retries", 0) + 1
            started = time.monotonic()
            try:
                response = self._http_request(
                    method,
                    url,
                    params=params,
                    json=json_body,
                    timeout=(WENI_CONNECT_TIMEOUT_SECONDS, WENI_READ_TIMEOUT_SECONDS),
                    allow_redirects=False,
                )

                if 300 <= response.status_code < 400:
                    raise WeniError(
                        "A API da Weni retornou um redirecionamento inesperado."
                    )

                if response.status_code == 401:
                    raise WeniError(
                        "Weni retornou 401. Verifique o token da API.", status_code=401
                    )
                if response.status_code == 403:
                    raise WeniError(
                        "Weni retornou 403 (acesso negado). Confira permissões do token e regras de acesso.",
                        status_code=403,
                    )

                if response.status_code in (408, 429) or response.status_code >= 500:
                    if attempt >= max_attempts:
                        if method.upper() != "GET":
                            raise WeniUncertainWrite(
                                f"Weni retornou HTTP {response.status_code}. Resultado incerto.",
                                status_code=response.status_code,
                            )
                        response.raise_for_status()
                    wait = float(2 ** (attempt - 1))
                    logging.warning(
                        "Weni HTTP %s indisponível/limitando requisições. "
                        "Tentativa %s/%s. Repetindo em %.1fs.",
                        response.status_code,
                        attempt,
                        max_attempts,
                        wait,
                    )
                    time.sleep(wait)
                    continue

                if response.status_code in (400, 422):
                    validation = self._validation_summary(
                        response,
                        json_body,
                        sensitive_values=(
                            self.session.headers.get("Authorization", "").removeprefix(
                                "Token "
                            ),
                        ),
                    )
                    raise WeniError(
                        f"Weni recusou os dados: HTTP {response.status_code}; motivo={validation['reason']}; campos={','.join(validation['fields']) or 'não informado'}. Operação: {operation}.",
                        status_code=response.status_code,
                        validation=validation,
                    )
                response.raise_for_status()
                if not response.content:
                    return {}
                return response.json()

            except RuntimeError:
                raise
            except (requests.RequestException, ValueError) as exc:
                if isinstance(exc, requests.RequestException):
                    last_status = getattr(exc.response, "status_code", None)
                    failure = classify_network_failure(exc)
                    last_error = failure.summary
                    last_phase = failure.phase or "indeterminada"
                    if not failure.retryable:
                        break
                    if attempt < max_attempts:
                        refresh_network_route(
                            reason="falha recuperável ao acessar Weni",
                            attempt=attempt
                            if isinstance(exc, requests.exceptions.ConnectionError)
                            else 1,
                        )
                else:
                    last_error = (
                        "[RESPOSTA_INVALIDA] A resposta da Weni não contém JSON válido."
                    )
                    last_phase = "resposta"
                if method.upper() == "POST":
                    error_class = WeniUncertainWrite
                if attempt >= max_attempts:
                    break
                wait = float(2 ** (attempt - 1))
                logging.warning(
                    "Falha temporária ao acessar Weni: %s Tentativa %s/%s. "
                    "Repetindo em %.1fs. Operação=%s | fase=%s | "
                    "conexão=%ss | resposta=%ss | decorrido=%.1fs.",
                    last_error,
                    attempt,
                    max_attempts,
                    wait,
                    operation,
                    last_phase,
                    WENI_CONNECT_TIMEOUT_SECONDS,
                    WENI_READ_TIMEOUT_SECONDS,
                    time.monotonic() - started,
                )
                time.sleep(wait)

        raise error_class(
            f"Não foi possível acessar a API da Weni. Diagnóstico: {last_error} "
            f"Operação: {operation}; fase={last_phase}; "
            f"limites: conexão={WENI_CONNECT_TIMEOUT_SECONDS}s, "
            f"resposta={WENI_READ_TIMEOUT_SECONDS}s.",
            status_code=last_status,
        ) from None

    def _get_json(
        self,
        url: str,
        params: dict[str, Any] | None = None,
    ) -> Any:
        return self._request_json("GET", url, params=params)

    def _post_json(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        return self._request_json(
            "POST",
            url,
            params=params,
            json_body=json_body,
        )

    @staticmethod
    def extract_results(
        payload: Any,
        *,
        metrics: dict[str, float] | None = None,
    ) -> tuple[list[dict[str, Any]], str | None]:
        results = payload.get("results") if isinstance(payload, dict) else payload
        if not isinstance(results, list):
            raise WeniError(
                "A API da Weni retornou uma página sem lista de resultados."
            )

        received = len(results)
        invalid = sum(not isinstance(item, dict) or not item for item in results)
        if metrics is not None:
            for key, count in (
                ("page_items_received", received),
                ("page_items_valid", received - invalid),
                ("page_items_invalid", invalid),
            ):
                metrics[key] = metrics.get(key, 0) + count
        cursor = payload.get("next") if isinstance(payload, dict) else None
        if invalid or (
            cursor is not None and (not isinstance(cursor, str) or not cursor.strip())
        ):
            reason = "itens inválidos" if invalid else "cursor inválido"
            raise WeniError(
                f"Página da Weni rejeitada por {reason}. Recebidos={received}, "
                f"válidos={received - invalid}, descartados={invalid}. "
                "Nenhum registro desta página foi entregue."
            )
        return results, cursor

    @staticmethod
    def _page_url(base_url: str, cursor: str) -> str:
        # Aceita referências relativas e absolutas só na rota HTTPS original.
        invalid = "A paginação da Weni retornou um destino inválido."
        if re.search(r"[\s\\#\x00-\x1f\x7f]|%(?![0-9a-fA-F]{2})", cursor):
            raise WeniError(invalid)
        try:
            endpoint = urlsplit(base_url)
            supplied = urlsplit(cursor)
            if (supplied.scheme and not supplied.netloc) or cursor.startswith("///"):
                raise WeniError(invalid)
            target = urlsplit(urljoin(base_url, cursor))
            if (
                target.scheme != "https"
                or target.hostname != endpoint.hostname
                or (target.port if target.port is not None else 443)
                != (endpoint.port if endpoint.port is not None else 443)
                or target.username is not None
                or target.password is not None
                or target.path != endpoint.path
            ):
                raise WeniError(invalid)
        except ValueError:
            raise WeniError(invalid) from None
        # Não reenviar a autoridade recebida da API, mesmo quando equivalente.
        return endpoint._replace(query=target.query).geturl()

    def _iter_paginated(
        self,
        base_url: str,
        params: dict[str, Any] | None = None,
        *,
        item_label: str,
        max_results: int | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Valida a página inteira antes de entregar o primeiro item ao consumidor."""
        if max_results is not None and max_results <= 0:
            return

        def page_key(query: str):
            return tuple(sorted(parse_qsl(query, keep_blank_values=True)))

        url: str | None = self._page_url(base_url, base_url)
        visited = {page_key(urlsplit(base_url).query)}
        if params:
            visited.add(page_key(urlencode(params, doseq=True)))
        page = 1
        result_count = 0
        while url:
            payload = self._get_json(url, params=params if page == 1 else None)
            page_results, cursor = self.extract_results(
                payload, metrics=self._http_metrics
            )
            url = None
            if cursor is not None:
                url = self._page_url(base_url, cursor)
                key = page_key(urlsplit(url).query)
                if key in visited:
                    raise WeniError(
                        "A paginação da Weni repetiu uma página. Leitura interrompida."
                    )
                visited.add(key)
            logging.debug(
                "Weni %s página %s: recebidos=%s, válidos=%s, descartados=0.",
                item_label,
                page,
                len(page_results),
                len(page_results),
            )
            for result in page_results:
                result_count += 1
                yield result
                if max_results is not None and result_count >= max_results:
                    return
            page += 1

    def _list_paginated(
        self,
        base_url: str,
        params: dict[str, Any] | None = None,
        *,
        item_label: str,
        max_results: int | None = None,
    ) -> list[dict[str, Any]]:
        with TaskProgress(
            f"Consulta Weni: {item_label}",
            None,
            unit="registros",
            batch_size=WENI_PROGRESS_BATCH_SIZE,
            interval=WENI_PROGRESS_INTERVAL_SECONDS,
        ) as progress:
            return list(
                progress.track(
                    self._iter_paginated(
                        base_url,
                        params,
                        item_label=item_label,
                        max_results=max_results,
                    )
                )
            )

    def iter_group_contacts(self, group_uuid: str):
        for contact in self._iter_paginated(
            WENI_CONTACTS_API_URL,
            {"deleted": "false", "group": group_uuid, "limit": 1000},
            item_label="integrantes da Recompra",
        ):
            if not any(
                isinstance(g, dict) and g.get("uuid") == group_uuid
                for g in contact.get("groups", [])
            ):
                raise WeniError(
                    "A API não confirmou o filtro do grupo; auditoria interrompida."
                )
            yield contact

    def iter_contacts(
        self,
        after: datetime | None = None,
        limit: int = PAGE_LIMIT,
    ) -> Iterator[dict[str, Any]]:
        """Stream contacts page by page without loading the entire contact base."""
        params: dict[str, Any] = {
            "deleted": "false",
            "order_by": "modified_on",
            "limit": limit,
        }
        if after is not None:
            params["after"] = self.format_datetime(after)
        with TaskProgress(
            "Consulta Weni: contatos",
            None,
            unit="registros",
            batch_size=WENI_PROGRESS_BATCH_SIZE,
            interval=WENI_PROGRESS_INTERVAL_SECONDS,
        ) as progress:
            yield from progress.track(
                self._iter_paginated(
                    WENI_CONTACTS_API_URL,
                    params,
                    item_label="contatos",
                )
            )

    def list_contacts(
        self,
        after: datetime | None = None,
        limit: int = PAGE_LIMIT,
    ) -> list[dict[str, Any]]:
        return list(self.iter_contacts(after=after, limit=limit))

    def get_contact(
        self,
        *,
        uuid: str | None = None,
        urn: str | None = None,
    ) -> dict[str, Any] | None:
        if not uuid and not urn:
            raise ValueError("Informe uuid ou urn para localizar o contato.")
        params: dict[str, Any] = {"deleted": "false"}
        if uuid:
            params["uuid"] = uuid
        if urn:
            params["urn"] = urn
        payload = self._get_json(WENI_CONTACTS_API_URL, params=params)
        results, cursor = self.extract_results(payload)
        if uuid and (
            cursor or len(results) > 1 or (results and results[0].get("uuid") != uuid)
        ):
            raise WeniError("A consulta por UUID retornou um contato divergente ou ambíguo.")
        return results[0] if results else None

    def list_messages(
        self,
        *,
        after: datetime | None = None,
        before: datetime | None = None,
        contact: str | None = None,
        urn: str | None = None,
        folder: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {}
        if after is not None:
            params["after"] = self.format_datetime(after)
        if before is not None:
            params["before"] = self.format_datetime(before)
        if contact:
            params["contact"] = contact
        if urn:
            params["urn"] = urn
        if folder:
            params["folder"] = folder
        max_results = None
        if limit is not None:
            max_results = max(1, int(limit))
            params["limit"] = min(max_results, PAGE_LIMIT)
        return self._list_paginated(
            WENI_MESSAGES_API_URL,
            params,
            item_label="mensagens",
            max_results=max_results,
        )

    def list_ctwa_events(
        self, *, after: datetime, before: datetime
    ) -> list[dict[str, Any]]:
        if not self._profile_verified:
            self._check_profile_org()
        return list(
            self._iter_paginated(
                WENI_EVENTS_API_URL,
                {
                    "date_start": self.format_datetime(after),
                    "date_end": self.format_datetime(before),
                    "event_name": "ctwa",
                },
                item_label="eventos CTWA",
            )
        )

    def create_contact(self, *, name, urns, fields):
        """Criação tem tentativa única: um timeout não autoriza repetir o POST."""
        if not self._profile_verified:
            self._check_profile_org()
        retry = self.retry_mutations
        self.retry_mutations = False
        try:
            return self._post_json(
                WENI_CONTACTS_API_URL,
                json_body={
                    "name": name,
                    "urns": urns,
                    "fields": {
                        str(k): str(v)
                        for k, v in fields.items()
                        if v is not None and str(v).strip()
                    },
                },
            )
        finally:
            self.retry_mutations = retry

    def rename_contact(self, contact_uuid: str, name: str) -> Any:
        if not contact_uuid or not name.strip():
            raise ValueError("UUID e nome são obrigatórios para renomear o contato.")
        retry = self.retry_mutations
        self.retry_mutations = False
        try:
            return self._post_json(
                WENI_CONTACTS_API_URL,
                params={"uuid": contact_uuid},
                json_body={"name": name.strip()},
            )
        finally:
            self.retry_mutations = retry

    def update_contact_fields(
        self,
        contact_uuid: str,
        fields: dict[str, Any],
        *,
        retry_guard=None,
    ) -> dict[str, Any]:
        if not contact_uuid:
            raise ValueError("UUID do contato não informado.")
        clean_fields = {
            str(key): value
            for key, value in fields.items()
            if str(key).strip()
            and value is not None
            and (
                str(value).strip() != "" or (key in AD_CLEARABLE_FIELDS and value == "")
            )
        }
        if not clean_fields:
            return {"skipped": True, "reason": "nenhum campo para atualizar"}
        return self._write_contact(
            contact_uuid, fields=clean_fields, retry_guard=retry_guard
        )

    def contact_group_action(
        self,
        contact_uuid: str,
        *,
        action: str,
        group: str,
        retry_guard=None,
    ) -> dict[str, Any]:
        if action not in {"add", "remove"}:
            raise ValueError("Ação de grupo deve ser 'add' ou 'remove'.")
        if not contact_uuid:
            raise ValueError("UUID do contato não informado.")
        if not group.strip():
            raise ValueError("Grupo da Weni não informado.")
        return self._write_contact(
            contact_uuid, action=action, group=group, retry_guard=retry_guard
        )

    def _write_contact(
        self, uuid, *, fields=None, action=None, group=None, retry_guard=None
    ):
        """Uma operação lógica, no máximo um reenvio após confirmar o que falta."""

        def count(key):
            self._http_metrics[key] = self._http_metrics.get(key, 0) + 1

        count("writes_requested")
        confirmed = False
        target = dict(fields=fields, action=action, group=group)
        remaining = fields
        try:
            for attempt in range(2):
                try:
                    if fields is not None:
                        result = self._post_json(
                            WENI_CONTACTS_API_URL,
                            params={"uuid": uuid},
                            json_body={"fields": remaining},
                        )
                    else:
                        result = self._post_json(
                            WENI_CONTACT_ACTIONS_API_URL,
                            json_body={
                                "contacts": [uuid],
                                "action": action,
                                "group": group,
                            },
                        )
                except WeniUncertainWrite:
                    if not self.retry_mutations and action == "add":
                        # Em especial, não atravessar o prazo de admissão da
                        # Recompra com uma nova tentativa após resposta perdida.
                        raise
                    time.sleep(1.0)
                    result = None

                if isinstance(result, dict) and result.get("uuid") == uuid:
                    try:
                        if not pending_contact_changes(result, uuid, **target):
                            confirmed = True
                            return result
                    except WeniConfirmationPending:
                        pass  # resposta parcial do POST, exigir a leitura completa
                current = self.get_contact(uuid=uuid)
                if current is None:
                    raise WeniConfirmationPending(
                        "Contato ausente na releitura da Weni."
                    )
                remaining = pending_contact_changes(current, uuid, **target)
                if not remaining:
                    confirmed = True
                    return current
                if attempt or not self.retry_mutations:
                    break
                if retry_guard is not None:
                    if not retry_guard(current, remaining):
                        break
                elif fields is not None:
                    # Sem revisão não há prova do valor anterior para sobrescrever.
                    break
                count("retries")
            if action == "add":
                raise WeniGroupNotVisible(
                    "Inclusão no grupo pendente de confirmação na Weni."
                )
            raise WeniConfirmationPending("Alteração pendente de confirmação na Weni.")
        finally:
            count("writes_confirmed" if confirmed else "writes_pending")

    def interrupt_contact_flows(self, contact_uuid: str) -> None:
        """Interrompe os fluxos do contato exato, sem repetir mutações."""
        self._dedup_mutation(
            "POST",
            WENI_CONTACT_ACTIONS_API_URL,
            contact_uuid,
            {"contacts": [contact_uuid], "action": "interrupt"},
        )

    def delete_contact(self, contact_uuid: str) -> None:
        """Exclusão usada somente depois da revisão e das validações de identidade."""
        self._dedup_mutation("DELETE", WENI_CONTACTS_API_URL, contact_uuid)

    def _dedup_mutation(self, method, url, contact_uuid, body=None):
        from uuid import UUID

        try:
            parsed = UUID(contact_uuid)
            valid = parsed.int and str(parsed) == contact_uuid.lower()
        except (ValueError, TypeError, AttributeError):
            valid = False
        if not valid:
            raise ValueError("UUID inválido para a deduplicação.")
        if self.retry_mutations:
            raise ValueError("A deduplicação exige cliente com retry_mutations=False.")
        return self._request_json(
            method,
            url,
            params={"uuid": contact_uuid} if method == "DELETE" else None,
            json_body=body,
        )

    def list_fields(self, key: str | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {}
        if key:
            params["key"] = key
        return self._list_paginated(
            WENI_FIELDS_API_URL,
            params,
            item_label="campos",
        )

    def list_groups(self, name: str | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {}
        if name:
            params["name"] = name
        return self._list_paginated(
            WENI_GROUPS_API_URL,
            params,
            item_label="grupos",
        )

    def list_campaigns(self) -> list[dict[str, Any]]:
        return self._list_paginated(
            "https://flows.weni.ai/api/v2/campaigns.json", {}, item_label="campanhas"
        )

    def list_campaign_events(self, campaign_uuid: str) -> list[dict[str, Any]]:
        return self._list_paginated(
            "https://flows.weni.ai/api/v2/campaign_events.json",
            {"campaign": campaign_uuid},
            item_label="eventos de campanha",
        )

    def get_org(self) -> dict[str, Any]:
        return self._get_json("https://flows.weni.ai/api/v2/org.json")

    def get_flow_definition(self, flow_uuid: str) -> dict[str, Any]:
        return self._get_json(
            "https://flows.weni.ai/api/v2/definitions.json", params={"flow": flow_uuid}
        )

    def _check_profile_org(self) -> None:
        from runtime_profile import segment

        expected = (
            "Delivery Pets Líder" if segment() == "PET" else "Delivery FarmaLíder"
        )
        org = self.get_org()
        if not isinstance(org, dict) or org.get("name") != expected:
            raise WeniError(
                f"O token da Weni não pertence à organização {expected}. "
                f"Perfil selecionado: {segment()}. Confira a configuração do segmento."
            )
        self._profile_verified = True
        logging.info("Weni: organização confirmada no diagnóstico: %s.", expected)

    def test_connection(self) -> dict[str, Any]:
        self._check_profile_org()
        payload = self._get_json(
            WENI_CONTACTS_API_URL,
            params={"deleted": "false", "limit": 1},
        )
        results, _ = self.extract_results(payload)
        return {"ok": True, "sample_count": len(results)}

    def test_update_access(self, opt_out_group: str) -> dict[str, Any]:
        # Somente leitura. Confirma acesso aos recursos necessários sem alterar
        # nenhum contato durante o diagnóstico.
        self._check_profile_org()
        logging.info(
            "Weni: teste somente leitura de contatos | GET /api/v2/contacts.json | "
            "conexão=%ss | resposta=%ss.",
            WENI_CONNECT_TIMEOUT_SECONDS,
            WENI_READ_TIMEOUT_SECONDS,
        )
        contacts_payload = self._get_json(
            WENI_CONTACTS_API_URL,
            params={"deleted": "false", "limit": 1},
        )
        contacts, _ = self.extract_results(contacts_payload)
        messages_payload = self._get_json(
            WENI_MESSAGES_API_URL,
            params={"folder": "incoming", "limit": 1},
        )
        messages, _ = self.extract_results(messages_payload)
        groups = self.list_groups(opt_out_group)
        return {
            "ok": True,
            "sample_contacts": len(contacts),
            "sample_messages": len(messages),
            "opt_out_group_found": any(
                str(item.get("name") or "").strip().casefold()
                == opt_out_group.strip().casefold()
                for item in groups
            ),
        }


# NexoFlow 1.5.13
