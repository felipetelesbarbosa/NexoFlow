"""Um único Noturno por destino FARMA. Queda do executor conserva a trava."""

from uuid import UUID, uuid5

from ds_backend.contract import StorageError, identifier

STATE = "noturno_comercial_farma"


def transition(store, *, origem, tentativa, acao):
    if (
        store.segment != "FARMA"
        or origem not in ("windows", "hub")
        or acao not in ("adquirir", "liberar", "conferir")
    ):
        raise StorageError("DS_TRAVA_PARAMETROS_INVALIDOS")
    attempt = identifier(tentativa)
    receipt = str(uuid5(UUID(attempt), "adquirir" if acao == "conferir" else acao))
    with store.connect() as conn:
        store.lock_state(conn, STATE)
        row = conn.execute(
            "SELECT versao, documento FROM farma.nf_estados WHERE nome=%s FOR UPDATE",
            (STATE,),
        ).fetchone()
        version, current = (row["versao"], row["documento"]) if row else (0, {})
        owner = current.get("tentativa") == attempt and current.get("origem") == origem
        held = current.get("estado") == "ocupado"
        previous = conn.execute(
            "SELECT recibo FROM farma.nf_estado_recibos WHERE id=%s", (receipt,)
        ).fetchone()
        if previous:
            if (
                not owner
                or held != (acao != "liberar")
                or version != previous["recibo"].get("version")
            ):
                raise StorageError("DS_TRAVA_TENTATIVA_ENCERRADA")
            return previous["recibo"]
        if acao == "conferir":
            raise StorageError("DS_TRAVA_DONO_DIVERGENTE")
        if acao == "adquirir" and held:
            raise StorageError("DS_TRAVA_NOTURNO_EM_USO")
        if acao == "liberar" and not (held and owner):
            raise StorageError("DS_TRAVA_DONO_DIVERGENTE")
        document = {
            "origem": origem,
            "tentativa": attempt,
            "estado": "ocupado" if acao == "adquirir" else "livre",
        }
        return store.write_state(conn, STATE, version, document, receipt)
