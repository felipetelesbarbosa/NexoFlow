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
from executor import AMBIENTE, API, ZONE, fonte, segredo, sessao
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
    def __init__(self, status):
        self.status = status


def consultar(sess, consulta, pagina):
    try:
        with sess.get(API + "pedidos/pet", params={
            "dataInicio": consulta.start, "dataFim": consulta.api_end, "pagina": pagina,
            "limite": consulta.limit, "token": fonte()["FARMALIDER_API_TOKEN"]
        }, timeout=(4, 15), allow_redirects=False) as resposta:
            codigo = resposta.status_code
            dados = resposta.json() if codigo == 200 else empty_history_envelope(codigo, resposta.text, pagina, consulta.limit)
    except (RequestException, ValueError):
        raise OrigemIndisponivel(0) from None
    if dados is None:
        raise OrigemIndisponivel(codigo)
    try:
        linhas, total, _ = page_envelope(dados, consulta, pagina)
    except (KeyError, TypeError, ValueError):
        raise OrigemIndisponivel(0) from None
    esperado = min(consulta.limit, max(0, total - (pagina - 1) * consulta.limit))
    if len(linhas) != esperado:
        raise OrigemIndisponivel(0)
    return linhas, total


def ancora(sess, inicio, fim):
    linhas, total = consultar(sess, HistoryQuery("PET", inicio, fim, 1), 1)
    return str(linhas[0]["capa"]["id"]) if linhas else "", total


def guardar(db, linhas, consulta):
    ids = []
    for linha in linhas:
        capa = linha["capa"]
        oid = identity(capa["id"])
        if not oid or capa.get("segmento") != "PET" or not consulta.contains(capa["emissao"]):
            raise ValueError("pedido_fora_do_recorte")
        registro = normalize_order(linha, "PET", datetime.now(ZONE))
        if not registro["date"]:
            raise ValueError("pedido_sem_data_validada")
        anterior = db.execute("SELECT registro FROM pedidos WHERE pedido=%s FOR UPDATE", (oid,)).fetchone()
        if anterior:
            registro = preserve_item_positions(anterior[0], registro)
        dia = datetime.fromisoformat(registro["date"]).astimezone(ZONE).date()
        db.execute("""INSERT INTO pedidos VALUES (%s,%s,%s) ON CONFLICT(pedido) DO UPDATE SET
            dia=excluded.dia, registro=excluded.registro WHERE pedidos.registro IS DISTINCT FROM excluded.registro""",
            (oid, dia, Jsonb(registro)))
        ids.append(oid)
    return ids


def conferir(inicio, fim, limite_segundos):
    if fim >= datetime.now(ZONE).date().isoformat() or date.fromisoformat(inicio) > date.fromisoformat(fim):
        raise ValueError("usar_intervalo_fechado")
    prazo = time.monotonic() + limite_segundos
    with sessao() as sess, psycopg.connect(segredo("dsn"), autocommit=True) as db:
        bloqueio = "historico-pet-" + inicio + "-" + fim
        if not db.execute("SELECT pg_try_advisory_lock(hashtext(current_database()),hashtext(%s))",(bloqueio,)).fetchone()[0]:
            raise RuntimeError("historico_em_execucao")
        primeiro, total = ancora(sess, inicio, fim)
        chave = sha256(f"pet-v1|{inicio}|{fim}|{primeiro}|{total}".encode()).hexdigest()
        paginas = deque((16, i) for i in range(1, ceil(total / 16) + 1))
        ids = []
        pendentes = []
        while paginas and time.monotonic() < prazo:
            tamanho, numero = paginas.popleft()
            lote = f"{chave}.{tamanho}.{numero}"
            anterior = db.execute("SELECT resultado FROM recibos WHERE rotina='historico-pagina' AND execucao=%s",(lote,)).fetchone()
            if anterior:
                ids.extend(anterior[0]["pedidos"])
                continue
            consulta = HistoryQuery("PET", inicio, fim, tamanho)
            try:
                linhas, contagem = consultar(sess, consulta, numero)
            except OrigemIndisponivel as erro:
                if tamanho > 1 and (erro.status >= 500 or erro.status == 0):
                    base = (numero - 1) * tamanho
                    paginas.extend((1,i) for i in range(base + 1,min(base+tamanho,total) + 1))
                else:
                    pendentes.append((tamanho,numero,erro.status))
                if erro.status in (401,403,429):
                    break
                continue
            if contagem != total:
                raise ValueError("origem_alterada_retome")
            with db.transaction():
                db.execute("SELECT pg_advisory_xact_lock(hashtext(current_database()),hashtext('pet-pedidos'))")
                novos = guardar(db, linhas, consulta)
                db.execute("INSERT INTO recibos VALUES ('historico-pagina',%s,%s)", (lote, Jsonb({"pedidos":novos})))
            ids.extend(novos)
        unicos = set(ids)
        completo = False
        ancora_final = "pendente"
        if not pendentes and not paginas and len(unicos) == len(ids) == total and time.monotonic() < prazo:
            try:
                completo = ancora(sess, inicio, fim) == (primeiro, total)
                ancora_final = "confirmada" if completo else "origem_alterada"
            except OrigemIndisponivel:
                ancora_final = "origem_indisponivel"
        observados = db.execute("SELECT count(*) FROM pedidos WHERE dia BETWEEN %s AND %s", (inicio,fim)).fetchone()[0]
        estados = dict(db.execute("SELECT registro->>'state',count(*) FROM pedidos WHERE dia BETWEEN %s AND %s GROUP BY 1",(inicio,fim)).fetchall())
        resultado = dict(execucao=str(uuid4()), ambiente=AMBIENTE, inicio=inicio, fim=fim, total_api=total,
                         distintos_lidos=len(unicos), persistidos=observados, estados_oficiais=estados,
                         cobertura_completa=completo and observados==total, pendencias_http=len(pendentes),
                         paginas_na_fila=len(paginas), ancora_final=ancora_final,
                         leitura=datetime.now(ZONE).isoformat())
        db.execute("INSERT INTO recibos VALUES ('historico',%s,%s)", (resultado["execucao"],Jsonb(resultado)))
        print(json.dumps(resultado,ensure_ascii=False), flush=True)
        return resultado


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("inicio")
    parser.add_argument("fim")
    parser.add_argument("--segundos", type=int, default=480)
    args = parser.parse_args()
    try:
        r = conferir(args.inicio,args.fim,args.segundos)
    except OrigemIndisponivel as erro:
        print(json.dumps({"estado":"fonte_pendente","http":erro.status}),flush=True)
        sys.exit(2)
    sys.exit(0 if r["cobertura_completa"] else 2)
