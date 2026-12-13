"""Reconstrói pedidos PET a partir da API. Persiste evidência por página e confirma a cobertura."""

import argparse
import json
import sys
import time
from collections import deque
from datetime import date, datetime
from hashlib import sha256
from math import ceil
from uuid import uuid4

import psycopg
from executor import AMBIENTE, API, ZONE, fonte, prazo_429, segredo, sessao
from psycopg.types.json import Jsonb
from requests import RequestException

from order_history import (
    HistoryQuery,
    empty_history_envelope,
    identity,
    normalize_order,
    page_envelope,
    preserve_item_positions,
)


class OrigemIndisponivel(Exception):
    def __init__(self, status, motivo="ORIGEM_HTTP", retomar_em=None):
        self.status = status
        self.motivo = motivo
        self.retomar_em = retomar_em


class ConflitoDePagina(ValueError):
    """Somente um código local. A transação da página inteira deve ser desfeita."""


def consultar(sess, consulta, pagina):
    try:
        with sess.get(
            API + "pedidos/pet",
            params={
                "dataInicio": consulta.start,
                "dataFim": consulta.api_end,
                "pagina": pagina,
                "limite": consulta.limit,
                "token": fonte()["FARMALIDER_API_TOKEN"],
            },
            timeout=(4, 15),
            allow_redirects=False,
        ) as resposta:
            codigo = resposta.status_code
            if codigo == 429:
                raise OrigemIndisponivel(
                    429,
                    "LIMITE_ORIGEM",
                    prazo_429(resposta.headers.get("Retry-After")).isoformat(),
                )
            dados = (
                resposta.json()
                if codigo == 200
                else empty_history_envelope(
                    codigo, resposta.text, pagina, consulta.limit
                )
            )
    except ValueError:
        raise OrigemIndisponivel(None, "RESPOSTA_INVALIDA") from None
    except RequestException:
        raise OrigemIndisponivel(None, "FALHA_TRANSPORTE") from None
    if dados is None:
        raise OrigemIndisponivel(codigo)
    try:
        linhas, total, _ = page_envelope(dados, consulta, pagina)
    except (KeyError, TypeError, ValueError):
        raise OrigemIndisponivel(None, "PAGINA_INCOMPLETA") from None
    esperado = min(consulta.limit, max(0, total - (pagina - 1) * consulta.limit))
    if len(linhas) != esperado:
        raise OrigemIndisponivel(None, "PAGINA_INCOMPLETA")
    return linhas, total


def ancora(sess, inicio, fim):
    linhas, total = consultar(sess, HistoryQuery("PET", inicio, fim, 1), 1)
    if not linhas:
        return "", total
    try:
        primeiro = identity(linhas[0]["capa"]["id"])
        if not primeiro or linhas[0]["capa"]["segmento"] != "PET":
            raise ValueError()
    except (ValueError, KeyError, TypeError):
        raise OrigemIndisponivel(None, "ANCORA_INVALIDA") from None
    return primeiro, total


def guardar(db, linhas, consulta, anteriores, versoes):
    ids = []
    for linha in linhas:
        capa = linha["capa"]
        oid = identity(capa["id"])
        if (
            not oid
            or capa.get("segmento") != "PET"
            or not consulta.contains(capa["emissao"])
        ):
            raise ValueError("pedido_fora_do_recorte")
        registro = normalize_order(linha, "PET", datetime.now(ZONE))
        if not registro["date"]:
            raise ValueError("pedido_sem_data_validada")
        if oid in anteriores or oid in ids:
            raise ConflitoDePagina("PAGINAS_SOBREPOSTAS")
        if not registro["owner"]:
            raise ConflitoDePagina("TITULAR_PENDENTE")
        dia = datetime.fromisoformat(registro["date"]).astimezone(ZONE).date()
        anterior = db.execute(
            "SELECT registro,dia,xmin::text FROM pedidos WHERE pedido=%s FOR UPDATE",
            (oid,),
        ).fetchone()
        if (anterior[2] if anterior else None) != versoes.get(oid):
            raise ConflitoDePagina("PEDIDO_ATUALIZADO_DURANTE_LEITURA")
        if anterior:
            titular = identity(anterior[0].get("owner"))
            if anterior[1] != dia or (titular and titular != registro["owner"]):
                raise ConflitoDePagina("PEDIDO_DIVERGENTE")
            registro = preserve_item_positions(anterior[0], registro)
        db.execute(
            """INSERT INTO pedidos VALUES (%s,%s,%s) ON CONFLICT(pedido) DO UPDATE SET
            dia=excluded.dia, registro=excluded.registro WHERE pedidos.registro IS DISTINCT FROM excluded.registro""",
            (oid, dia, Jsonb(registro)),
        )
        ids.append(oid)
    return ids


def registrar(db, resultado, base=None):
    # Guardar o motivo e a mudança de geração no mesmo commit do recibo.
    with db.transaction():
        if base:
            db.execute(
                "INSERT INTO recibos VALUES ('historico-releitura',%s,%s)",
                (
                    resultado["execucao"],
                    Jsonb(dict(base=base, proxima=resultado["geracao"] + 1)),
                ),
            )
        if resultado.get("retomar_em") and resultado.get("http") == 429:
            db.execute(
                "INSERT INTO recibos VALUES ('historico-espera',%s,%s)",
                (resultado["execucao"], Jsonb(dict(ate=resultado["retomar_em"]))),
            )
        db.execute(
            "INSERT INTO recibos VALUES ('historico',%s,%s)",
            (resultado["execucao"], Jsonb(resultado)),
        )
    return resultado


def escalar(cursor):
    linha = cursor.fetchone()
    if linha is None:
        raise RuntimeError("leitura_de_controle_ausente")
    return linha[0]


def posicoes(numero, tamanho, total):
    inicio = (numero - 1) * tamanho
    return [(1, n) for n in range(inicio + 1, min(inicio + tamanho, total) + 1)]


def conferir(inicio, fim, limite_segundos):
    if fim >= datetime.now(ZONE).date().isoformat() or date.fromisoformat(
        inicio
    ) > date.fromisoformat(fim):
        raise ValueError("usar_intervalo_fechado")
    prazo = time.monotonic() + limite_segundos
    with sessao() as sess, psycopg.connect(segredo("dsn"), autocommit=True) as db:
        bloqueio = "historico-pet-" + inicio + "-" + fim
        if not escalar(
            db.execute(
                "SELECT pg_try_advisory_lock(hashtext(current_database()),hashtext(%s))",
                (bloqueio,),
            )
        ):
            raise RuntimeError("historico_em_execucao")
        recibo: dict[str, object] = dict(
            execucao=str(uuid4()),
            ambiente=AMBIENTE,
            inicio=inicio,
            fim=fim,
            cobertura_completa=False,
        )
        espera = escalar(
            db.execute("""SELECT max((resultado->>'ate')::timestamptz)
                               FROM recibos WHERE rotina='historico-espera'""")
        )
        falha = None
        try:
            if espera and espera > datetime.now(ZONE):
                raise OrigemIndisponivel(None, "AGUARDANDO_ORIGEM", espera.isoformat())
            primeiro, total = ancora(sess, inicio, fim)
        except OrigemIndisponivel as erro:
            return registrar(
                db,
                dict(
                    recibo,
                    leitura=datetime.now(ZONE).isoformat(),
                    motivo=erro.motivo,
                    http=erro.status,
                    retomar_em=erro.retomar_em,
                    ancora_final="pendente",
                    total_api=None,
                    distintos_lidos=0,
                    paginas_na_fila=None,
                    pendencias_http=int(erro.status is not None),
                ),
            )
        raiz = sha256(f"pet-v1|{inicio}|{fim}|{primeiro}|{total}".encode()).hexdigest()
        versoes = dict(
            db.execute(
                "SELECT pedido,xmin::text FROM pedidos WHERE dia BETWEEN %s AND %s",
                (inicio, fim),
            ).fetchall()
        )
        geracao = escalar(
            db.execute(
                """SELECT coalesce(max((resultado->>'proxima')::bigint),0)
            FROM recibos WHERE rotina='historico-releitura' AND resultado->>'base'=%s""",
                (raiz,),
            )
        )
        chave = f"{raiz}.g{geracao}" if geracao else raiz
        invalidar = None
        paginas = deque((16, i) for i in range(1, ceil(total / 16) + 1))
        ids = set()
        pendentes = []
        while paginas and time.monotonic() < prazo:
            tamanho, numero = paginas.popleft()
            lote = f"{chave}.{tamanho}.{numero}"
            anterior = db.execute(
                "SELECT resultado FROM recibos WHERE rotina='historico-pagina' AND execucao=%s",
                (lote,),
            ).fetchone()
            if anterior:
                conhecidos = (
                    anterior[0].get("pedidos")
                    if isinstance(anterior[0], dict)
                    else None
                )
                esperados = min(tamanho, total - (numero - 1) * tamanho)
                if (
                    not isinstance(conhecidos, list)
                    or len(conhecidos) != esperados
                    or any(
                        not identity(oid) or identity(oid) != oid for oid in conhecidos
                    )
                    or (numero == 1 and conhecidos[0] != primeiro)
                ):
                    invalidar = "RECIBO_INCOMPATIVEL"
                    break
                if len(set(conhecidos)) != len(conhecidos) or ids.intersection(
                    conhecidos
                ):
                    invalidar = "PAGINAS_SOBREPOSTAS"
                    break
                ids.update(conhecidos)
                continue
            if (
                tamanho > 1
                and db.execute(
                    "SELECT 1 FROM recibos WHERE rotina='historico-divisao' AND execucao=%s",
                    (lote,),
                ).fetchone()
            ):
                paginas.extendleft(reversed(posicoes(numero, tamanho, total)))
                continue
            consulta = HistoryQuery("PET", inicio, fim, tamanho)
            try:
                linhas, contagem = consultar(sess, consulta, numero)
            except OrigemIndisponivel as erro:
                if tamanho > 1 and (erro.status is None or erro.status >= 500):
                    # Persistir a divisão antes da primeira consulta filha. Na retomada,
                    # pular filhas confirmadas sem voltar a consultar a página maior.
                    db.execute(
                        "INSERT INTO recibos VALUES ('historico-divisao',%s,%s)",
                        (lote, Jsonb(dict(motivo=erro.motivo, http=erro.status))),
                    )
                    paginas.extendleft(reversed(posicoes(numero, tamanho, total)))
                else:
                    falha = erro
                    pendentes.append((tamanho, numero, erro.status))
                if erro.status in (401, 403, 429):
                    break
                continue
            if contagem != total:
                invalidar = "TOTAL_ALTERADO"
                break
            try:
                with db.transaction():
                    db.execute(
                        "SELECT pg_advisory_xact_lock(hashtext(current_database()),hashtext('pet-pedidos'))"
                    )
                    novos = guardar(db, linhas, consulta, ids, versoes)
                    if numero == 1 and novos and novos[0] != primeiro:
                        raise ConflitoDePagina("ANCORA_ALTERADA")
                    db.execute(
                        "INSERT INTO recibos VALUES ('historico-pagina',%s,%s)",
                        (lote, Jsonb({"pedidos": novos})),
                    )
                ids.update(novos)
            except ConflitoDePagina as erro:
                if str(erro) in {"PAGINAS_SOBREPOSTAS", "ANCORA_ALTERADA"}:
                    invalidar = str(erro)
                    break
                # Conflito de titular fica sem recibo de página, pronto para reconsulta.
                pendentes.append((tamanho, numero, None))
                falha = OrigemIndisponivel(None, str(erro))
            except (KeyError, TypeError, ValueError, OverflowError, ArithmeticError):
                pendentes.append((tamanho, numero, None))
                falha = OrigemIndisponivel(None, "PEDIDO_INVALIDO")
        ancora_final = "pendente"
        if not invalidar and not pendentes and not paginas:
            if len(ids) != total:
                invalidar = "CARDINALIDADE_DIVERGENTE"
            elif time.monotonic() < prazo:
                try:
                    if ancora(sess, inicio, fim) == (primeiro, total):
                        ancora_final = "confirmada"
                    else:
                        ancora_final = "origem_alterada"
                        invalidar = "ANCORA_ALTERADA"
                except OrigemIndisponivel as erro:
                    falha = erro
                    ancora_final = "origem_indisponivel"
        # Contagem, IDs e estados da mesma fotografia. Uma base com o mesmo número
        # de pedidos pode conter IDs diferentes ou titulares ainda não comprovados.
        with db.transaction():
            db.execute(
                "SELECT pg_advisory_xact_lock(hashtext(current_database()),hashtext('pet-pedidos'))"
            )
            linhas = db.execute(
                """SELECT registro->>'state',count(*),count(*) FILTER
                (WHERE pedido=ANY(%s) AND registro->>'owner' ~ '^[0-9]{1,30}$' AND registro->>'owner' !~ '^0+$')
                FROM pedidos WHERE dia BETWEEN %s AND %s GROUP BY 1""",
                (list(ids), inicio, fim),
            ).fetchall()
            estados = {estado: n for estado, n, _ in linhas}
            observados = sum(estados.values())
            if ancora_final == "confirmada" and (
                observados != total or sum(row[2] for row in linhas) != total
            ):
                invalidar = "BASE_DIVERGENTE"
            completo = ancora_final == "confirmada" and not invalidar
            recibo.update(
                total_api=total,
                geracao=geracao,
                distintos_lidos=len(ids),
                persistidos=observados,
                estados_oficiais=estados,
                cobertura_completa=completo,
                pendencias_http=sum(p[2] is not None for p in pendentes),
                paginas_na_fila=ceil(total / 16)
                if invalidar
                else len(paginas) + len(pendentes),
                ancora_final=ancora_final,
                motivo=invalidar
                or (falha.motivo if falha else None if completo else "LIMITE_DE_TEMPO"),
                http=falha.status if falha else None,
                retomar_em=falha.retomar_em if falha else None,
                leitura=datetime.now(ZONE).isoformat(),
            )
            registrar(db, recibo, raiz if invalidar else None)
        return recibo


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("inicio")
    parser.add_argument("fim")
    parser.add_argument("--segundos", type=int, default=480)
    args = parser.parse_args()
    r = conferir(args.inicio, args.fim, args.segundos)
    print(json.dumps(r, ensure_ascii=False), flush=True)
    sys.exit(0 if r["cobertura_completa"] else 2)
