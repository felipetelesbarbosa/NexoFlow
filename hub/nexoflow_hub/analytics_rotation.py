"""Fila de dias fechados da FARMA. O chamador mantém a trava exclusiva de Analytics."""

import json
from datetime import date, timedelta

PENDING = "analytics-recorte-pendente.json"
QUEUE = "analytics-dias-pendentes.json"


def select_day(directory, scope, now, hold, write):
    """Uma leitura por execução. O recorte principal conserva seu próprio SQLite."""
    queue = directory / QUEUE
    state = (
        json.loads(queue.read_text()) if queue.exists() else {"dias": {}, "ate": None}
    )
    days = state["dias"]
    yesterday = now.date() - timedelta(days=1)
    last = date.fromisoformat(scope["fim"])
    if state["ate"]:
        last = max(last, date.fromisoformat(state["ate"]))
    if last < yesterday:
        for offset in range(1, (yesterday - last).days + 1):
            day = last + timedelta(days=offset)
            if hold and hold.inicio <= day <= hold.fim:
                continue
            days.setdefault(day.isoformat(), 0)
        state["ate"] = yesterday.isoformat()
        write(state, queue)
    if not days or now.hour % 2 == 0:
        return None
    # Uma resposta de limite não deve motivar troca de recorte para nova tentativa.
    previous = directory / "analytics-ultima-tentativa.json"
    if previous.exists() and json.loads(previous.read_text()).get("http_origem") == 429:
        return None
    eligible = []
    for key, attempts in days.items():
        day = date.fromisoformat(key)
        if (
            key != day.isoformat()
            or day > yesterday
            or type(attempts) is not int
            or attempts < 0
        ):
            raise ValueError("FILA_ANALYTICS_INVALIDA")
        if hold and hold.inicio <= day <= hold.fim:
            continue
        eligible.append((attempts, -day.toordinal(), key))
    if not eligible:
        return None
    key = min(eligible)[2]
    workdir = directory / ("analytics-dia-" + key)
    workdir.mkdir(mode=0o700, exist_ok=True)
    marker = workdir / PENDING
    daily = {"inicio": key, "fim": key}
    if marker.exists():
        if json.loads(marker.read_text()) != daily:
            raise ValueError("CURSOR_ANALYTICS_DIVERGENTE")
    elif (workdir / "analytics-pendente.sqlite3").exists():
        raise ValueError("CURSOR_ANALYTICS_SEM_RECORTE")
    else:
        write(daily, marker)
    days[key] += 1
    write(state, queue)
    return workdir, daily


def confirm_day(directory, report, write):
    """Somente após gravar o recibo. Não promover uma leitura histórica à última geral."""
    queue = directory / QUEUE
    state = json.loads(queue.read_text())
    key = report["inicio"]
    if key != report["fim"] or key not in state["dias"]:
        raise ValueError("RECIBO_ANALYTICS_DIVERGENTE")
    workdir = directory / ("analytics-dia-" + date.fromisoformat(key).isoformat())
    if (
        report.get("dia_confirmado") is not True
        or not report["paginacao_completa"]
        or not (workdir / "analytics-ultima-leitura.sqlite3").is_file()
        or (workdir / PENDING).exists()
    ):
        raise ValueError("RECIBO_ANALYTICS_INCOMPLETO")
    write(report, workdir / "analytics-ultima-leitura.json")
    del state["dias"][key]
    write(state, queue)
