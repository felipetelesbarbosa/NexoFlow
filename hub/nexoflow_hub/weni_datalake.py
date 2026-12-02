"""Coleta incremental de aberturas nativas de ticket da FarmaLíder."""

import ast
import json
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from time import monotonic
from urllib.parse import urljoin, urlsplit
from uuid import UUID

import httpx

BASE = "https://flows.weni.ai/api/v2/"
EVENTS = BASE + "events.json"
SUCCESS = "Ticket created successfully! Response: "
INTERVAL = timedelta(minutes=5)
ALERT_AFTER = 3 * INTERVAL


class DataError(ValueError):
    """A mensagem contém somente um código de operação."""


def stamp(value):
    if not isinstance(value, str):
        raise DataError("HORARIO_INVALIDO")
    try:
        result = datetime.fromisoformat(value)
    except ValueError:
        raise DataError("HORARIO_INVALIDO") from None
    if result.tzinfo is None:
        raise DataError("HORARIO_SEM_FUSO")
    return result.astimezone(UTC)


def iso(value):
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def retry_after(value, now):
    value = (value or "").strip()
    try:
        if value.isascii() and value.isdecimal():
            return max(now + timedelta(seconds=int(value)), now + timedelta(seconds=1))
        when = parsedate_to_datetime(value)
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        return max(when.astimezone(UTC), now + timedelta(seconds=1))
    except (ValueError, OverflowError):
        return now + INTERVAL


def ticket(row, project):
    if not isinstance(row, dict) or row.get("key") != "tool_result":
        raise DataError("FORMATO_EVENTO")
    if row.get("value") != "open-ticket":
        return None
    if row.get("event_name") != "weni_nexus_data" or row.get("value_type") != "string":
        raise DataError("ORIGEM_EVENTO")
    meta = row.get("metadata")
    tool = meta.get("tool_result") if isinstance(meta, dict) else None
    if not isinstance(tool, dict) or tool.get("tool_name") != "open-ticket":
        raise DataError("FERRAMENTA_DIVERGENTE")
    params = tool.get("parameters")
    if not isinstance(params, list):
        raise DataError("PROJETO_AUSENTE")
    projects = [
        p.get("value")
        for p in params
        if isinstance(p, dict) and p.get("name") == "project_id"
    ]
    if len(projects) != 1 or not isinstance(projects[0], str):
        raise DataError("PROJETO_AMBIGUO")
    try:
        source_project = str(UUID(projects[0]))
    except ValueError:
        raise DataError("PROJETO_INVALIDO") from None
    if source_project != project:
        return None
    result = tool.get("result")
    if not isinstance(result, str):
        raise DataError("RESULTADO_INVALIDO")
    if not result.startswith(SUCCESS):
        return None
    literal = result[len(SUCCESS) :]
    if len(literal) > 65536:
        raise DataError("RESULTADO_EXCESSIVO")
    try:
        tree = ast.parse(literal, mode="eval")
        if not isinstance(tree.body, ast.Dict) or sum(1 for _ in ast.walk(tree)) > 4096:
            raise ValueError()
        keys = [k.value for k in tree.body.keys if isinstance(k, ast.Constant)]
        if keys.count("uuid") != 1:
            raise ValueError()
        payload = ast.literal_eval(tree)
        raw = payload["uuid"]
        if not isinstance(raw, str) or str(UUID(raw)) != raw.lower():
            raise ValueError()
    except (SyntaxError, ValueError, TypeError, RecursionError, KeyError):
        raise DataError("TICKET_SEM_UUID_RAIZ_VALIDO") from None
    return str(UUID(raw)), stamp(row.get("date"))


def pages(client, token, start, end, *, deadline=None):
    params = {
        "date_start": iso(start),
        "date_end": iso(end),
        "key": "tool_result",
        "value": "open-ticket",
    }
    url = EVENTS
    seen = set()
    while url:
        if deadline is not None and monotonic() >= deadline:
            raise DataError("TEMPO_DE_LEITURA_ESGOTADO")
        dest = urlsplit(url)
        if (dest.scheme, dest.netloc, dest.path) != (
            "https",
            "flows.weni.ai",
            "/api/v2/events.json",
        ) or dest.fragment:
            raise DataError("DESTINO_PAGINACAO_INVALIDO")
        if url in seen:
            raise DataError("PAGINACAO_INCOMPLETA")
        if len(seen) >= 120:
            raise DataError("LIMITE_DE_PAGINAS_DA_JANELA")
        seen.add(url)
        response = client.get(url, params=params, headers={"Authorization": token})
        response.raise_for_status()
        body = response.json()
        if isinstance(body, list):
            yield body
            return
        if not isinstance(body, dict) or not isinstance(body.get("results"), list):
            raise DataError("FORMATO_PAGINA")
        yield body["results"]
        next_page = body.get("next")
        if next_page is not None and (
            not isinstance(next_page, str) or not next_page.strip()
        ):
            raise DataError("CURSOR_INVALIDO")
        url = urljoin(EVENTS, next_page) if next_page else ""
        params = None


def initialize(db):
    db.executescript("""
      CREATE TABLE IF NOT EXISTS controle(chave TEXT PRIMARY KEY, valor TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS revisoes(inicio TEXT NOT NULL, fim TEXT NOT NULL,
        tentar_em TEXT NOT NULL, PRIMARY KEY(inicio,fim));
      CREATE TABLE IF NOT EXISTS falhas_execucao(execucao TEXT PRIMARY KEY, instante TEXT NOT NULL,
        motivos TEXT NOT NULL, janelas INTEGER NOT NULL, alerta INTEGER NOT NULL);
      CREATE TABLE IF NOT EXISTS incidentes(dia TEXT NOT NULL,motivo TEXT NOT NULL,
        ultima TEXT NOT NULL,total INTEGER NOT NULL,PRIMARY KEY(dia,motivo));
      CREATE TABLE IF NOT EXISTS tickets(id TEXT PRIMARY KEY, ocorrido TEXT NOT NULL,
        visto TEXT NOT NULL, recibo TEXT, recebido TEXT, tentado TEXT, conflito INTEGER NOT NULL DEFAULT 0);
    """)


def maintain(db, now):
    cutoff = iso(now - timedelta(days=30))
    db.execute("DELETE FROM incidentes WHERE ultima<=?", (cutoff,))
    # A primeira leitura e a última tentativa são telemetria do coletor.
    # O horário de origem e o de confirmação integram o recibo durável.
    db.execute(
        """UPDATE tickets SET visto='',tentado=NULL
           WHERE recibo IS NOT NULL AND visto<>'' AND recebido<=?""",
        (cutoff,),
    )
    db.execute("DELETE FROM falhas_execucao WHERE instante<=?", (cutoff,))
    db.commit()


def record_errors(db, now, reasons):
    instant = iso(now)
    db.executemany(
        """INSERT INTO incidentes VALUES(?,?,?,1)
           ON CONFLICT(dia,motivo) DO UPDATE SET ultima=excluded.ultima,total=total+1""",
        [(instant[:10], reason, instant) for reason in reasons],
    )
    db.commit()


def weni_request_stage(error):
    # Algumas exceções de transporte não carregam o request.
    try:
        request = error.request
    except RuntimeError:
        return None
    if request.method == "GET" and request.url.host == "flows.weni.ai":
        return {
            "/api/v2/org.json": "WENI_CONSULTA_PROJETO",
            "/api/v2/events.json": "WENI_CONSULTA_EVENTOS",
        }.get(request.url.path)
    return None


def delivery_failure(error):
    if isinstance(error, httpx.HTTPStatusError):
        return f"RECEPTOR_HTTP_{error.response.status_code}"
    if isinstance(error, httpx.TimeoutException):
        return "RECEPTOR_TIMEOUT"
    if isinstance(error, httpx.TransportError):
        return "RECEPTOR_TRANSPORTE"
    if isinstance(error, (json.JSONDecodeError, UnicodeDecodeError)):
        return "RECEPTOR_JSON_INVALIDO"
    if isinstance(error, DataError):
        if str(error) == "RECIBO_NAO_CONFIRMADO":
            return "RECEPTOR_RECIBO_NAO_CONFIRMADO"
        if str(error) in {"HORARIO_INVALIDO", "HORARIO_SEM_FUSO"}:
            return "RECEPTOR_HORARIO_INVALIDO"
        if str(error) == "UUID_RECIBO_INVALIDO":
            return "RECEPTOR_UUID_INVALIDO"
    return "RECEPTOR_RESPOSTA_INVALIDA"


def collect(db, read, send, clock, project, *, deadline=None):
    db.execute(
        "INSERT OR IGNORE INTO controle(chave,valor) VALUES('projeto',?)", (project,)
    )
    if db.execute("SELECT valor FROM controle WHERE chave='projeto'").fetchone() != (
        project,
    ):
        raise DataError("VOLUME_DE_OUTRO_PROJETO")
    db.commit()
    now = clock()
    maintain(db, now)
    recent = now - timedelta(minutes=15)
    lookback = timedelta(days=1)
    step = timedelta(minutes=15)
    errors: set[str] = set()
    counts = {"janelas_completas": 0, "janelas_incompletas": 0, "entregues": 0}

    def marker(key, default):
        row = db.execute("SELECT valor FROM controle WHERE chave=?", (key,)).fetchone()
        return stamp(row[0]) if row else default

    def save(key, value):
        db.execute(
            "INSERT INTO controle VALUES(?,?) ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor",
            (key, iso(value)),
        )
        db.commit()

    resume_at = marker("weni_retomar_em", None)
    source_stopped = resume_at is not None and now < resume_at
    if source_stopped:
        errors.add("WENI_AGUARDANDO_RETRY_AFTER")

    def window(start, end, *, retry=False):
        nonlocal resume_at, source_stopped
        if source_stopped:
            return False, False
        split_retry = False
        ok = True
        all_pages = True
        try:
            for batch in read(start, end):
                for row in batch:
                    try:
                        item = ticket(row, project)
                    except DataError as error:
                        errors.add(str(error))
                        ok = False
                        continue
                    if not item:
                        continue
                    ident, occurred = item
                    if not start <= occurred <= end:
                        errors.add("EVENTO_FORA_DA_JANELA")
                        ok = False
                        continue
                    db.execute(
                        """INSERT INTO tickets(id,ocorrido,visto) VALUES(?,?,?)
                      ON CONFLICT(id) DO UPDATE SET
                      conflito=CASE WHEN (tickets.tentado IS NOT NULL OR tickets.recibo IS NOT NULL) AND excluded.ocorrido<tickets.ocorrido
                                    THEN 1 ELSE tickets.conflito END,
                      ocorrido=CASE WHEN tickets.tentado IS NULL AND tickets.recibo IS NULL THEN min(tickets.ocorrido,excluded.ocorrido)
                                    ELSE tickets.ocorrido END""",
                        (ident, iso(occurred), iso(clock())),
                    )
                db.commit()
        except (httpx.HTTPError, DataError, json.JSONDecodeError) as exc:
            source_stopped = True
            if (
                isinstance(exc, httpx.HTTPStatusError)
                and exc.response.status_code == 429
            ):
                resume_at = retry_after(
                    exc.response.headers.get("Retry-After"), clock()
                )
                save("weni_retomar_em", resume_at)
                errors.add("WENI_LIMITE_DE_CONSULTAS")
            else:
                split_retry = (
                    retry
                    and end - start > 2 * step
                    and (
                        isinstance(exc, httpx.ReadTimeout)
                        or isinstance(exc, DataError)
                        and str(exc) == "LIMITE_DE_PAGINAS_DA_JANELA"
                    )
                )
                errors.add(
                    str(exc)
                    if isinstance(exc, DataError)
                    else "LEITURA_WENI_INCOMPLETA"
                )
            if isinstance(exc, httpx.HTTPError):
                stage = weni_request_stage(exc)
                if stage:
                    errors.add(stage)
            if isinstance(exc, httpx.HTTPStatusError):
                errors.add(f"WENI_HTTP_{exc.response.status_code}")
            elif isinstance(exc, httpx.TimeoutException):
                errors.add("WENI_TIMEOUT")
            elif isinstance(exc, httpx.TransportError):
                errors.add("WENI_TRANSPORTE")
            elif isinstance(exc, json.JSONDecodeError):
                errors.add("WENI_JSON_INVALIDO")
            ok = False
            all_pages = False
        if ok:
            db.execute(
                "DELETE FROM revisoes WHERE inicio>=? AND fim<=?",
                (iso(start), iso(end)),
            )
        else:
            intervals = [(start, end)]
            if split_retry:
                # A troca pela dívida das duas metades é atômica; os limites
                # sobrepostos preservam o evento no instante da divisão.
                middle = start + (end - start) / 2
                intervals = [(start, middle), (middle - timedelta(seconds=1), end)]
                db.execute(
                    "DELETE FROM revisoes WHERE inicio=? AND fim=?",
                    (iso(start), iso(end)),
                )
            db.executemany(
                """INSERT INTO revisoes VALUES(?,?,?) ON CONFLICT(inicio,fim)
                          DO UPDATE SET tentar_em=excluded.tentar_em""",
                [(iso(a), iso(b), iso(now + step)) for a, b in intervals],
            )
        db.commit()
        counts["janelas_completas" if ok else "janelas_incompletas"] += 1
        return ok, all_pages

    activated = marker("ativado", now)
    save("ativado", activated)
    coverage_start = marker("inicio_cobertura", activated - timedelta(minutes=15))
    save("inicio_cobertura", coverage_start)
    frontier = marker("continuo", recent)
    save("continuo", frontier)
    retries = db.execute(
        "SELECT inicio,fim FROM revisoes WHERE tentar_em<=? ORDER BY tentar_em,inicio LIMIT 1",
        (iso(now),),
    ).fetchone()
    hot_ok, hot_pages = window(recent, now)
    if frontier >= recent:
        if hot_ok and now >= frontier:
            save("continuo", now)
    else:
        if hot_pages:
            end = min(frontier + step, now)
            if window(frontier - timedelta(seconds=1), end)[0]:
                save("continuo", now if hot_ok and end >= recent else end)

    if retries:
        pending_window = db.execute(
            "SELECT 1 FROM revisoes WHERE inicio=? AND fim=?", retries
        ).fetchone()
        if pending_window:
            window(stamp(retries[0]), stamp(retries[1]), retry=True)

    def revisit(key, oldest, until, width):
        start = marker(key, oldest)
        if start >= until:
            start = oldest
        end = min(start + width, until)
        scan_start = start - timedelta(seconds=1)
        bounds = (iso(scan_start), iso(end))
        scheduled = (
            bounds == retries
            or db.execute(
                "SELECT 1 FROM revisoes WHERE inicio=? AND fim=?", bounds
            ).fetchone()
        )
        if not scheduled:
            if source_stopped:
                save(key, start)
                return
            # Antes de avançar a varredura, window confirma a leitura ou
            # persiste o intervalo para reconferência pelo prazo da fila.
            window(scan_start, end)
        save(key, oldest if end >= until else end)

    revisit("revisita", now - lookback, recent, step)
    revisit(
        "revisita_longa", now - timedelta(days=30), now - lookback, timedelta(hours=3)
    )

    pending = db.execute(
        "SELECT id,ocorrido FROM tickets WHERE recibo IS NULL ORDER BY tentado,visto,id LIMIT 200"
    ).fetchall()
    for ident, occurred in pending:
        if deadline is not None and monotonic() >= deadline:
            errors.add("ENTREGA_ADIADA")
            break
        db.execute("UPDATE tickets SET tentado=? WHERE id=?", (iso(clock()), ident))
        db.commit()
        try:
            receipt = send(
                {
                    "evento_id": ident,
                    "tipo": "atendimento_transferido",
                    "ocorrido_em": occurred,
                }
            )
            if not isinstance(receipt, dict) or receipt.get("estado") != "CONFIRMADO":
                raise DataError("RECIBO_NAO_CONFIRMADO")
            try:
                receipt_id = str(UUID(str(receipt.get("recibo"))))
            except ValueError:
                raise DataError("UUID_RECIBO_INVALIDO") from None
            received = iso(stamp(receipt.get("recebido_em")))
            db.execute(
                "UPDATE tickets SET recibo=?,recebido=? WHERE id=?",
                (receipt_id, received, ident),
            )
            db.commit()
            counts["entregues"] += 1
        except (ValueError, httpx.HTTPError) as error:
            errors.add("ENTREGA_SEM_CONFIRMACAO")
            errors.add(delivery_failure(error))
    remaining, conflicts = db.execute(
        "SELECT count(*) FILTER (WHERE recibo IS NULL),count(*) FILTER (WHERE conflito=1) FROM tickets"
    ).fetchone()
    reviews = db.execute("SELECT count(*) FROM revisoes").fetchone()[0]
    if reviews:
        errors.add("JANELAS_PARA_RECONFERIR")
    if conflicts:
        errors.add("HORARIO_ORIGINAL_DIVERGENTE")
    read_until = marker("continuo", recent)
    if read_until < now:
        errors.add("LEITURA_CONTINUA_ATRASADA")
    blocked_at = db.execute(
        """SELECT min(instante) FROM (
             SELECT ocorrido AS instante FROM tickets
               WHERE ocorrido>=? AND (recibo IS NULL OR conflito=1)
             UNION ALL
             SELECT max(inicio, ?) FROM revisoes WHERE fim>=?
           )""",
        (iso(coverage_start),) * 3,
    ).fetchone()[0]
    confirmed_until = min(read_until, stamp(blocked_at)) if blocked_at else read_until
    if errors or remaining:
        failing_since = marker("parcial_desde", now)
        save("parcial_desde", failing_since)
    else:
        db.execute("DELETE FROM controle WHERE chave='parcial_desde'")
        failing_since = None
    record_errors(db, now, errors)
    # Reentregas de tickets já conhecidos pelo Hub têm recibo anterior à observação.
    sample = db.execute(
        """SELECT ocorrido,visto,recebido FROM tickets
      WHERE ocorrido>=? AND recebido>=visto AND visto>=ocorrido AND conflito=0 ORDER BY visto DESC LIMIT 1""",
        (iso(activated),),
    ).fetchone()
    latency = None
    if sample:
        opened, detected, stored = map(stamp, sample)
        latency = {
            "ocorrido_em": iso(opened),
            "primeira_leitura": iso(detected),
            "confirmado_hub": iso(stored),
            "segundos_ate_leitura": (detected - opened).total_seconds(),
            "segundos_ate_hub": (stored - opened).total_seconds(),
        }
    return {
        **counts,
        "ambiente": "homologacao",
        "corte": iso(now),
        "leitura_continua_ate": iso(read_until),
        "inicio_cobertura": iso(coverage_start),
        "confirmado_hub_ate": iso(confirmed_until)
        if confirmed_until > coverage_start
        else None,
        "weni_retomar_em": iso(resume_at)
        if resume_at is not None and clock() < resume_at
        else None,
        "parcial_desde": iso(failing_since) if failing_since is not None else None,
        "alerta_persistente": failing_since is not None
        and now - failing_since >= ALERT_AFTER,
        "estado": "parcial" if errors or remaining else "confirmado",
        "motivos": sorted(errors),
        "entregas_pendentes": remaining,
        "janelas_para_reconferir": reviews,
        "latencia_observada": latency,
    }
