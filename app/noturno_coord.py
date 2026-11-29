"""Protocolo compartilhado pelo Noturno Windows e pelo worker do Hub."""

from uuid import uuid4, uuid5

from ds_backend.contract import StorageError, digest


class CommercialRun:
    def __init__(self, origin, transition):
        self.attempt = uuid4()
        self.origin = origin
        self.transition = transition
        self.version = None

    def _confirm(self, action):
        receipt = self.transition(
            origem=self.origin, tentativa=str(self.attempt), acao=action
        )
        document = {
            "tentativa": str(self.attempt),
            "origem": self.origin,
            "estado": "ocupado" if action == "adquirir" else "livre",
        }
        if (
            not isinstance(receipt, dict)
            or receipt.get("state") != "CONFIRMADO"
            or receipt.get("id") != str(uuid5(self.attempt, action))
            or receipt.get("hash") != digest(document)
            or type(receipt.get("version")) is not int
            or receipt["version"] < 1
        ):
            raise StorageError("DS_TRAVA_RECIBO_INCERTO")
        if action == "adquirir":
            self.version = receipt["version"]
        elif self.version is None or receipt["version"] != self.version + 1:
            raise StorageError("DS_TRAVA_RECIBO_INCERTO")

    def acquire(self):
        self._confirm("adquirir")

    def release(self):
        self._confirm("liberar")


def run_windows(run, summary):
    from ds_backend.client import UNCERTAIN_RESPONSE_ERRORS, Client
    from project_paths import load_private_settings

    client = Client.from_settings(load_private_settings())
    try:

        def transition(**data):
            try:
                return client.call("/v1/noturno/coordenar", data)
            except StorageError as exc:
                if str(exc) not in UNCERTAIN_RESPONSE_ERRORS:
                    raise
            return client.call("/v1/noturno/coordenar", data)

        guard = CommercialRun("windows", transition)
        guard.acquire()
        code = run()
        if code in {0, 3} and summary.get("fluxo_completo"):
            guard.release()
        return code
    finally:
        client.close()
