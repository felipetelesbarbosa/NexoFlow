"""Confere e migra repasses PET em uma cópia de homologação já preparada."""

import argparse
import json
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

ZONE = ZoneInfo("America/Belem")


def exigir(condicao, motivo):
    if not condicao:
        raise ValueError(motivo)


def sem_duplicatas(pares):
    dados = dict(pares)
    exigir(len(pares) == len(dados), "Chave duplicada no mapa")
    return dados


def instante(valor):
    dt = datetime.fromisoformat(valor)
    exigir(dt.tzinfo is not None, "Horário sem fuso")
    return dt.astimezone(ZONE).isoformat()


def fila_embutida(progresso, dia):
    if not progresso or "_nf_fila" not in progresso:
        return None
    fila = progresso["_nf_fila"]
    exigir(
        isinstance(fila, dict)
        and all(
            isinstance(fila.get(k), str) and fila[k].strip() for k in ("id", "geracao")
        )
        and type(fila.get("tentativas")) is int
        and fila["tentativas"] >= 0
        and fila.get("segmento", "PET") == "PET"
        and fila.get("dia", dia) == dia
        and fila.get("ambiente", "homologacao") == "homologacao",
        "Controle legado incompatível",
    )
    # Campos auxiliares permanecem em progresso. Nunca copiar o objeto
    # privado inteiro para o controle que participa do recibo.
    controle = {
        "id": fila["id"],
        "geracao": fila["geracao"],
        "tentativas": fila["tentativas"],
        "primeira_observacao": instante(fila["primeira_observacao"]),
        "origem": "legado",
    }
    if "repasse" in fila:
        r = fila["repasse"]
        exigir(
            isinstance(r, dict)
            and isinstance(r.get("execucao"), str)
            and r["execucao"].strip()
            and type(r.get("ordem")) is int
            and r["ordem"] >= 0
            and fila.get("origem_noturno", r["execucao"]) == r["execucao"],
            "Origem do repasse incompatível",
        )
        controle["repasse"] = dict(
            execucao=r["execucao"], ordem=r["ordem"], instante=instante(r["instante"])
        )
    if "espera" in fila:
        e = fila["espera"]
        exigir(
            isinstance(e, dict)
            and e.get("segmento") == "PET"
            and e.get("dia") == dia
            and e.get("geracao") == fila["geracao"]
            and all(type(e.get(k)) is int and e[k] > 0 for k in ("limite", "pagina"))
            and (
                [e["limite"], e["pagina"]] == [1, 1]
                or [e["limite"], e["pagina"]] in progresso["fila"]
            ),
            "Espera legada incompatível",
        )
        controle["espera"] = dict(
            segmento="PET",
            dia=dia,
            geracao=fila["geracao"],
            limite=e["limite"],
            pagina=e["pagina"],
            retomar_em=instante(e["retomar_em"]),
        )
    return controle


def controles_legados(db, mapa):
    exigir(
        set(mapa) == {"segmento", "ambiente", "repasses", "sem_repasse"}
        and mapa["segmento"] == "PET"
        and mapa["ambiente"] == "homologacao",
        "Mapa de outro ambiente ou segmento",
    )
    repasses, comuns = mapa["repasses"], mapa["sem_repasse"]
    exigir(isinstance(repasses, dict) and isinstance(comuns, list), "Mapa inválido")
    dias = set(repasses).union(comuns)
    exigir(
        dias and len(dias) == len(repasses) + len(comuns),
        "Janela duplicada ou mapa vazio",
    )
    abertas = {
        str(dia): (progresso, atualizado.astimezone(ZONE).isoformat(), controle)
        for dia, progresso, atualizado, controle in db.execute(
            "SELECT dia,progresso,atualizado,controle_pet FROM janelas WHERE NOT fechado"
        )
    }
    legadas = {dia for dia, (_, _, c) in abertas.items() if c is None}
    exigir(legadas <= dias <= abertas.keys(), "Mapa incompleto ou janela encerrada")
    usados = {c["id"] for d, (_, _, c) in abertas.items() if d not in dias}
    embutidas = {dia: fila_embutida(abertas[dia][0], dia) for dia in dias}
    fontes = {}
    for execucao, resultado in db.execute(
        """SELECT execucao,resultado FROM recibos WHERE rotina='noturno'
           AND (resultado->'dias' ?| %s OR jsonb_typeof(resultado->'dias') IS DISTINCT FROM 'object')""",
        (sorted(dias),),
    ):
        exigir(
            isinstance(resultado.get("dias"), dict), "Recibo do Noturno incompatível"
        )
        relacionados = dias.intersection(resultado["dias"])
        if "encaminhadas_ao_incremental" not in resultado:
            exigir(
                all(
                    resultado["dias"][d].get("conferido_ate_o_corte") is True
                    or embutidas[d] is not None
                    for d in relacionados
                ),
                "Recibo parcial sem identificação dos repasses",
            )
            continue
        enviados = resultado["encaminhadas_ao_incremental"]
        exigir(
            isinstance(enviados, list) and len(set(enviados)) == len(enviados),
            "Repasse ambíguo",
        )
        ids = [j.get("id") for j in resultado["dias"].values()]
        exigir(
            all(isinstance(i, str) and i and ids.count(i) == 1 for i in enviados),
            "ID sem janela inequívoca",
        )
        for dia in relacionados:
            janela = resultado["dias"][dia]
            if janela.get("id") in enviados:
                exigir(
                    dia in repasses and repasses[dia]["id"] == janela["id"],
                    "Repasse sem mapeamento",
                )
        fontes[execucao] = resultado

    previstos = {}
    posicoes = 0
    for dia in sorted(dias):
        progresso, atualizado, _ = abertas[dia]
        legado = embutidas[dia]
        controle: dict[str, object] = {"atualizado_legado": atualizado}
        if legado is not None:
            exigir(("repasse" in legado) == (dia in repasses), "Prioridade divergente")
            controle.update(legado)
        elif dia not in repasses:
            # Só a janela declarada sem repasse e sem ID legado recebe uma chave local.
            chave = f"PET/homologacao/{dia}/{atualizado}"
            controle.update(
                id=uuid5(NAMESPACE_URL, chave).hex,
                geracao=uuid5(NAMESPACE_URL, chave + "/geracao").hex,
                origem="legado",
                primeira_observacao=None,
                tentativas=0,
            )
        if dia in repasses:
            entrada = repasses[dia]
            exigir(
                set(entrada)
                == {
                    "id",
                    "geracao",
                    "noturno",
                    "primeira_observacao",
                    "tentativas",
                    "fila",
                },
                "Campos de repasse incompatíveis",
            )
            exigir(
                all(
                    isinstance(entrada[k], str) and entrada[k].strip()
                    for k in ("id", "geracao", "noturno")
                )
                and type(entrada["tentativas"]) is int
                and entrada["tentativas"] > 0,
                "Identidade ou tentativas inválidas",
            )
            oid, origem = entrada["id"], entrada["noturno"]
            prioridade = None
            if legado is not None:
                prioridade = legado["repasse"]
                exigir(
                    prioridade["execucao"] == origem
                    and all(
                        legado[k] == entrada[k] for k in ("id", "geracao", "tentativas")
                    )
                    and legado["primeira_observacao"]
                    == instante(entrada["primeira_observacao"]),
                    "Mapa divergente da fila embutida",
                )
            recibo = fontes.get(origem)
            janela = {}
            if recibo is not None:
                janela = recibo["dias"][dia]
                exigir(
                    recibo["segmento"] == "PET"
                    and recibo["ambiente"] == "homologacao"
                    and recibo["rotina"] == "noturno"
                    and recibo["execucao"] == origem
                    and janela["id"] == oid
                    and janela["fechado"] is False
                    and not janela.get("conferido_ate_o_corte")
                    and oid in recibo["encaminhadas_ao_incremental"],
                    "Origem não comprovada",
                )
                if prioridade is None:
                    prioridade = dict(
                        execucao=origem,
                        instante=instante(recibo["leitura"]),
                        ordem=recibo["encaminhadas_ao_incremental"].index(oid),
                    )
            if prioridade is None:
                raise ValueError("Faltam metadados de repasse na janela ou recibo")
            fila = entrada["fila"]
            exigir(
                isinstance(fila, list)
                and fila
                and fila == progresso["fila"]
                and all(
                    isinstance(p, list)
                    and len(p) == 2
                    and all(type(n) is int and n > 0 for n in p)
                    for p in fila
                )
                and len(set(map(tuple, fila))) == len(fila),
                "Posições pendentes divergentes",
            )
            posicoes += len(fila)
            primeira = instante(entrada["primeira_observacao"])
            leitura = prioridade["instante"]
            exigir(
                primeira <= leitura and primeira <= atualizado, "Cronologia divergente"
            )
            exigir(
                (
                    "primeira_observacao" not in janela
                    or instante(janela["primeira_observacao"]) == primeira
                )
                and janela.get("tentativas", 0) <= entrada["tentativas"]
                and janela.get("geracao", entrada["geracao"]) == entrada["geracao"]
                and progresso.get("geracao", entrada["geracao"]) == entrada["geracao"],
                "Histórico da janela divergente",
            )
            controle.update(
                id=oid,
                geracao=entrada["geracao"],
                tentativas=entrada["tentativas"],
                origem=f"noturno:{origem}",
                origem_noturno=origem,
                primeira_observacao=primeira,
                repasse=prioridade,
            )
        exigir(controle["id"] not in usados, "ID de janela em conflito")
        usados.add(controle["id"])
        previstos[dia] = controle
    return abertas, previstos, fontes, posicoes


def migrar(db, mapa, *, aplicar=None, reverter=None):
    exigir(aplicar is None or reverter is None, "Operações incompatíveis")
    gravar = aplicar is not None or reverter is not None
    with db.transaction():
        if not gravar:
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        banco, esquema = db.execute(
            "SELECT current_database(),current_schema()"
        ).fetchone()
        exigir(
            (banco == "nexoflow_datastudio_homologacao" and esquema == "pet_coleta")
            or (banco == "nexoflow_hub_hml" and esquema.startswith("pet_test_")),
            "Destino de homologação não confirmado",
        )
        db.execute(
            sql.SQL("SET LOCAL search_path TO {},pg_catalog").format(
                sql.Identifier(esquema)
            )
        )
        exigir(
            db.execute("""SELECT EXISTS(SELECT FROM pg_attribute WHERE attrelid=to_regclass('janelas')
               AND attname='controle_pet' AND atttypid='jsonb'::regtype
               AND NOT attisdropped AND NOT attnotnull)""").fetchone()[0],
            "Coluna de controle ausente ou incompatível",
        )
        if gravar:
            exigir(
                db.execute(
                    "SELECT pg_try_advisory_xact_lock(hashtext(current_database()),hashtext('pet-pedidos'))"
                ).fetchone()[0],
                "Coleta em andamento",
            )
            db.execute("LOCK TABLE janelas IN SHARE ROW EXCLUSIVE MODE NOWAIT")
            db.execute("LOCK TABLE recibos IN SHARE MODE NOWAIT")
        abertas, previstos, fontes, posicoes = controles_legados(db, mapa)
        base = {dia: abertas[dia][:2] for dia in previstos}
        dados = [banco, esquema, mapa, base, fontes, previstos]
        chave = sha256(json.dumps(dados, sort_keys=True).encode()).hexdigest()
        for controle in previstos.values():
            controle["migracao_repasses"] = chave
        aplicada = all(abertas[d][2] == c for d, c in previstos.items())
        vazia = all(abertas[d][2] is None for d in previstos)
        exigir(aplicada or vazia, "Controle já existente, parcial ou alterado")
        if gravar:
            exigir(
                (aplicar if aplicar is not None else reverter) == chave,
                "Conferência desatualizada",
            )
            if aplicada != (aplicar is not None):
                for dia, controle in previstos.items():
                    gravado = db.execute(
                        """UPDATE janelas SET controle_pet=%s WHERE dia=%s AND NOT fechado
                           RETURNING progresso,atualizado,controle_pet""",
                        (Jsonb(controle) if aplicar is not None else None, dia),
                    ).fetchone()
                    exigir(
                        gravado is not None
                        and gravado[0] == base[dia][0]
                        and gravado[1].astimezone(ZONE).isoformat() == base[dia][1]
                        and gravado[2] == (controle if aplicar is not None else None),
                        "A janela mudou durante a gravação",
                    )
                aplicada = aplicar is not None
        return dict(
            aplicada=aplicada,
            sha256=chave,
            janelas=len(previstos),
            repasses=len(mapa["repasses"]),
            posicoes=posicoes,
        )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn-arquivo", type=Path, required=True)
    parser.add_argument("--mapa", type=Path, required=True)
    modo = parser.add_mutually_exclusive_group(required=True)
    modo.add_argument("--conferir", action="store_true")
    modo.add_argument("--aplicar", metavar="SHA256")
    modo.add_argument("--reverter", metavar="SHA256")
    args = parser.parse_args(argv)
    try:
        mapa = json.loads(
            args.mapa.read_text(encoding="utf-8"), object_pairs_hook=sem_duplicatas
        )
        with psycopg.connect(
            args.dsn_arquivo.read_text().strip(), autocommit=True
        ) as db:
            resultado = migrar(db, mapa, aplicar=args.aplicar, reverter=args.reverter)
        print(json.dumps(resultado))
        return 0
    except (OSError, ValueError, TypeError, KeyError, AttributeError, psycopg.Error):
        print(
            "Migração PET bloqueada. Confira destino, esquema, trava, mapa, recibos e revisão."
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
