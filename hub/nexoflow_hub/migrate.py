"""Migração explícita; API/worker não migram o banco ao iniciar."""

import argparse
import json

import psycopg

from .config import Settings
from .store import SCHEMA_VERSION, Conflict, Store


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--rollback-schema-vazio", action="store_true")
    action.add_argument(
        "--verificar", action="store_true", help="Conferir o esquema em leitura."
    )
    parser.add_argument("--sha256-visao", help="Assinatura da visão de referência.")
    args = parser.parse_args()
    if args.sha256_visao is not None and not args.verificar:
        parser.error("Use --sha256-visao junto com --verificar.")
    if args.verificar:
        try:
            version, signature = Store(Settings.load()).inspect_schema()
        except (Conflict, psycopg.Error, ValueError, KeyError, OSError):
            print(json.dumps({"estado": "esquema_nao_confirmado"}))
            raise SystemExit(1) from None
        compatible = version == SCHEMA_VERSION and (
            args.sha256_visao is None or signature == args.sha256_visao
        )
        print(
            json.dumps(
                {
                    "versao": version,
                    "visao_sha256": signature,
                    "estado": "compativel" if compatible else "divergente",
                }
            )
        )
        if not compatible:
            raise SystemExit(1)
        return
    Store(Settings.load()).migrate(down=args.rollback_schema_vazio)
    print("Migração de homologação concluída.")


if __name__ == "__main__":
    main()
