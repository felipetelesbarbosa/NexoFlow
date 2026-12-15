"""Adapta apenas o executor com geração legada e fila em progresso._nf_fila."""

import inspect
from datetime import datetime
from hashlib import sha256

ORIGEM = "e5a1884c93407a15c9c8a4257a30e7041e58c2a188dd87e69449b70812ce64a8"


def espera_incremental(controles, agora):
    """No máximo duas vagas. Não antecipar nem deslocar um repasse prioritário."""
    vagas = 2
    proximas = []
    for meta in controles:
        meta = meta or {}
        if meta.get("noturno") and meta["noturno"] != meta.get("noturno_consumido"):
            return 0
        prazo = meta.get("reler_em")
        if not prazo:
            vagas -= 1
            continue
        restante = datetime.fromisoformat(prazo) - agora
        us = (
            restante.days * 86400 + restante.seconds
        ) * 1000000 + restante.microseconds
        if us <= 0:
            vagas -= 1
        elif us <= 1000000:
            proximas.append(us)
    return max(sorted(proximas)[:vagas], default=0) if vagas > 0 else 0


def portar(original: bytes) -> bytes:
    if sha256(original).hexdigest() != ORIGEM:
        raise ValueError("Executor fora da revisão esperada")
    codigo = original.decode()
    inicio = '    with psycopg.connect(segredo("dsn")) as db:\n        if not db.execute("select pg_try_advisory_xact_lock'
    fim = '        if rotina != "lgpd":\n            r["publicacao"]'
    if codigo.count(inicio) != 1 or codigo.count(fim) != 1:
        raise ValueError("Executor sem pontos de integração únicos")
    previa = """    espera_us = 0
    if rotina == "incremental":
        import time
        with psycopg.connect(segredo("dsn")) as previa:
            previa.execute("SET TRANSACTION READ ONLY")
            previa.execute("SET LOCAL statement_timeout='2s'")
            previo = previa.execute("select resultado from recibos where rotina=%s and execucao=%s",
                                    (rotina,x_n8n_execution_id)).fetchone()
            if previo:
                return previo[0]
            hoje = datetime.now(ZONE).date()
            controles = previa.execute(
                "select progresso->'_nf_fila' from janelas where not fechado and dia<%s",
                (hoje,),
            ).fetchall()
            espera_us = espera_incremental((c[0] for c in controles), datetime.now(ZONE))
        # Sem conexão, transação ou trava. Depois, conferir recibo e fila sob a trava original.
        if espera_us:
            time.sleep(espera_us / 1000000)
"""
    codigo = codigo.replace(inicio, previa + inicio)
    codigo = codigo.replace(
        fim,
        """        if rotina == "incremental":
            r["fila"]["espera_planejada_us"] = espera_us
"""
        + fim,
    )
    codigo += "\n\n" + inspect.getsource(espera_incremental)
    compile(codigo, "executor.py", "exec")
    return codigo.encode()
