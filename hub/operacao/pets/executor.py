"""Executor privado PET. O n8n aciona leituras e sincronização de consentimento."""
import hmac
import json
import os
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from uuid import UUID
from zoneinfo import ZoneInfo

import psycopg
import requests
from fastapi import FastAPI, Header, HTTPException
from leitura_diaria import ler_dia
from psycopg.types.json import Jsonb

from order_history import empty_history_envelope, normalize_order

app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
AMBIENTE=os.environ["AMBIENTE"]
if AMBIENTE not in {"homologacao", "producao"}:
    raise ValueError("Ambiente PET inválido")
ZONE=ZoneInfo("America/Belem")
WENI="https://flows.weni.ai/api/v2/"
API="https://api.farmalider.net.br:3200/farmalider/api/Delivery/"
GRUPOS={"sim":"Opt-In LGPD","não":"Opt-Out LGPD"}
def segredo(nome):
    return (Path("/run/pet")/nome).read_text().strip()
def fonte():
    return json.loads(segredo("fontes.json"))
def sessao():
    s=requests.Session()
    s.trust_env=False
    s.proxies={"https":"http://saida-pets:3128"}
    return s
def weni(sess,rota,params=None,post=None):
    if rota not in {"org","groups","contacts","contact_actions","campaigns","campaign_events"}:
        raise ValueError("rota não permitida")
    r=sess.request("POST" if post else "GET",WENI+rota+".json",params=params,json=post,
                   headers={"Authorization":"Token "+fonte()["WENI_API_TOKEN"]},
                   timeout=(5,25),allow_redirects=False)
    if r.status_code!=200 and not(post and r.status_code in {201,204}):
        raise RuntimeError("WENI_HTTP_"+str(r.status_code))
    return r.json() if r.content else {}
def paginar(sess,rota,params):
    vistos=set()
    for _ in range(300):
        v=weni(sess,rota,params)
        yield from v["results"]
        proxima=v.get("next")
        if not proxima:
            return
        u=urlparse(proxima)
        if u.scheme!="https" or u.hostname!="flows.weni.ai" or u.path!="/api/v2/"+rota+".json" or proxima in vistos:
            raise ValueError("paginação Weni inválida")
        vistos.add(proxima)
        params=parse_qs(u.query)
    raise RuntimeError("paginação Weni em análise")
def org(sess):
    if weni(sess,"org").get("name")!="Delivery Pets Líder":
        raise ValueError("organização divergente")


def corte_pedidos(db, hoje, noturno, recebidos=()):
    dias = [hoje - timedelta(days=1), hoje] if noturno else [hoje]
    for (dia,) in db.execute(
        "SELECT dia FROM janelas WHERE NOT fechado ORDER BY atualizado,dia LIMIT 2"
    ):
        if dia not in dias:
            dias.append(dia)
    janelas = {
        dia: (progresso, fechado, atualizado)
        for dia, progresso, fechado, atualizado in db.execute(
            "SELECT dia,progresso,fechado,atualizado FROM janelas WHERE dia=ANY(%s)",
            (dias,),
        )
    }
    # xmin serve apenas para comparar versões durante esta coleta. Na segunda
    # leitura, inclua também IDs que possam já estar registrados em outra data.
    versoes = {
        pedido: (dia, versao)
        for pedido, dia, versao in db.execute(
            """SELECT pedido,dia,xmin::text FROM pedidos
               WHERE dia=ANY(%s) OR pedido=ANY(%s)""",
            (dias, list(recebidos)),
        )
    }
    return dias, janelas, versoes


def ler_janela_pedidos(sess, dia, hoje, anteriores):
    from time import monotonic

    stamp = str(dia)
    registros = {}
    fim = monotonic() + 24
    chamadas = 0

    def ler(q, p):
        nonlocal chamadas
        chamadas += 1
        try:
            r = sess.get(
                API + "pedidos/pet",
                params=dict(
                    dataInicio=q.start,
                    dataFim=q.api_end,
                    limite=q.limit,
                    pagina=p,
                    token=fonte()["FARMALIDER_API_TOKEN"],
                ),
                timeout=(4, 9),
                allow_redirects=False,
            )
            return (
                r.status_code,
                r.json()
                if r.status_code == 200
                else empty_history_envelope(r.status_code, r.text, p, q.limit),
            )
        except (requests.RequestException, ValueError):
            return 0, None

    def aceitar(oid, raw):
        record = normalize_order(raw, "PET", datetime.now(ZONE))
        if record["id"] != oid or record["segment"] != "PET":
            raise ValueError("pedido divergente")
        registros[oid] = record

    progresso, ok = ler_dia(
        "PET",
        stamp,
        anteriores,
        ler,
        aceitar,
        lambda: monotonic() < fim and chamadas < 24,
    )
    # Se a âncora ou a contagem mudou, a página pertence a outro recorte.
    if progresso is None:
        registros.clear()
    resumo = {
        "informados": progresso["total"] if progresso else None,
        "lidos": len(progresso["lidos"]) if progresso else 0,
        "conferido_ate_o_corte": ok,
        "fechado": ok and dia < hoje,
    }
    return resumo, None if ok else progresso, registros


def recibo(db, rotina, execucao):
    row = db.execute(
        "SELECT resultado FROM recibos WHERE rotina=%s AND execucao=%s",
        (rotina, execucao),
    ).fetchone()
    return row[0] if row else None


def registrar(db, rotina, execucao, resultado):
    resultado.update(
        segmento="PET",
        ambiente=AMBIENTE,
        rotina=rotina,
        execucao=execucao,
        leitura=datetime.now(ZONE).isoformat(),
    )
    db.execute(
        "INSERT INTO recibos VALUES(%s,%s,%s)", (rotina, execucao, Jsonb(resultado))
    )
    return resultado


def conferir_sessao(db):
    if db.execute("SELECT pg_backend_pid()").fetchone()[0] != db.info.backend_pid:
        raise HTTPException(503, "A coleta PET requer conexão direta ao PostgreSQL")


def executar_pedidos(db, rotina, execucao):
    # Conexão direta dedicada à requisição. O histórico usa a mesma chave.
    conferir_sessao(db)
    if not db.execute(
        "SELECT pg_try_advisory_lock(hashtext(current_database()),hashtext('pet-pedidos'))"
    ).fetchone()[0]:
        raise HTTPException(409, "Rotina em execução")

    try:
        return coletar_pedidos(db, rotina, execucao)
    finally:
        # Aguarde a liberação antes de responder. A conexão também é fechada
        # pelo chamador, inclusive se houver perda de comunicação com o banco.
        if not db.closed:
            db.execute(
                "SELECT pg_advisory_unlock(hashtext(current_database()),hashtext('pet-pedidos'))"
            )


def coletar_pedidos(db, rotina, execucao):
    hoje = datetime.now(ZONE).date()
    noturno = rotina == "noturno"
    with db.transaction():
        anterior = recibo(db, rotina, execucao)
        if anterior is not None:
            return anterior
        corte = corte_pedidos(db, hoje, noturno)

    dias, janelas, versoes = corte
    resumos, progressos, pedidos = {}, {}, {}
    with sessao() as sess:
        for dia in dias:
            # ler_dia altera a fila recebida. O corte original precisa ficar intacto.
            progresso = deepcopy(janelas[dia][0]) if dia in janelas else None
            resumo, progressos[dia], registros = ler_janela_pedidos(
                sess, dia, hoje, progresso
            )
            resumos[str(dia)] = resumo
            for oid, registro in registros.items():
                if oid in pedidos or (oid in versoes and versoes[oid][0] != dia):
                    raise HTTPException(409, "Pedido PET com datas divergentes")
                pedidos[oid] = (dia, registro)

    with db.transaction():
        conferir_sessao(db)
        anterior = recibo(db, rotina, execucao)
        if anterior is not None:
            return anterior
        if corte_pedidos(db, hoje, noturno, pedidos) != corte:
            raise HTTPException(409, "Coleta PET alterada durante a leitura")
        for oid in sorted(pedidos):
            dia, registro = pedidos[oid]
            db.execute(
                """INSERT INTO pedidos(pedido,dia,registro) VALUES(%s,%s,%s)
                   ON CONFLICT(pedido) DO UPDATE SET dia=excluded.dia,registro=excluded.registro
                   WHERE pedidos.registro IS DISTINCT FROM excluded.registro""",
                (oid, dia, Jsonb(registro)),
            )
        for dia in sorted(dias):
            progresso = progressos[dia]
            db.execute(
                """INSERT INTO janelas VALUES(%s,%s,%s,now()) ON CONFLICT(dia) DO UPDATE SET
                   progresso=excluded.progresso,fechado=excluded.fechado,atualizado=now()""",
                (
                    dia,
                    Jsonb(progresso) if progresso else None,
                    resumos[str(dia)]["fechado"],
                ),
            )
        completo = all(d["conferido_ate_o_corte"] for d in resumos.values())
        return registrar(
            db,
            rotina,
            execucao,
            {
                "dias": resumos,
                "estado": "concluida" if completo else "parcial",
            },
        )


def decisao(contato):
    valor=str((contato.get("fields") or {}).get("opt_in_lgpd") or "").strip().casefold()
    return "não" if valor=="nao" else valor
def membros(c):
    if not isinstance(c.get("groups"),list):
        raise ValueError("grupos ausentes")
    return {g["uuid"] for g in c["groups"]}
def contato(sess,uid):
    lista=weni(sess,"contacts",{"uuid":uid})["results"]
    if len(lista)!=1 or lista[0]["uuid"]!=uid:
        return None
    return lista[0]
def sincronizar(db,sess):
    org(sess)
    ids={}
    for valor,nome in GRUPOS.items():
        grupos=[g["uuid"] for g in paginar(sess,"groups",{"name":nome}) if g["name"]==nome]
        if len(grupos)!=1:
            raise ValueError("grupo LGPD não identificado")
        ids[valor]=grupos[0]
    corte=datetime.now(UTC)-timedelta(minutes=15)
    row=db.execute("select instante from cursores where nome='lgpd'").fetchone()
    inicio=(row[0]-timedelta(minutes=5)) if row else corte-timedelta(hours=24)
    final=min(corte,inicio+timedelta(hours=25))
    for c in paginar(sess,"contacts",{"after":inicio.isoformat(),"before":final.isoformat(),"deleted":"false"}):
        uid=str(UUID(c["uuid"]))
        valor=decisao(c)
        if valor not in ids or membros(c).intersection(ids.values())!={ids[valor]}:
            db.execute("insert into lgpd_pendente(uid) values(%s) on conflict do nothing",(uid,))
    db.execute("insert into cursores values('lgpd',%s) on conflict(nome) do update set instante=excluded.instante",(final,))
    confirmados=previstos=aguardando=0
    for (u,) in db.execute("select uid from lgpd_pendente where retomar<=now() order by retomar,uid limit 40").fetchall():
        uid=str(u)
        c=contato(sess,uid)
        if not c:
            db.execute("delete from lgpd_pendente where uid=%s",(u,))
            continue
        v=decisao(c)
        if v not in ids:
            aguardando+=1
            db.execute("update lgpd_pendente set retomar=now()+interval '4 hours' where uid=%s",(u,))
            continue
        alvo=ids[v]
        outro=next(g for g in ids.values() if g!=alvo)
        if AMBIENTE=="homologacao":
            previstos+=int(membros(c).intersection(ids.values())!={alvo})
        else:
            for acao,grupo in (("add",alvo),("remove",outro)):
                c=contato(sess,uid)
                if not c or decisao(c)!=v:
                    break
                atuais=membros(c)
                if acao=="remove" and alvo not in atuais:
                    break
                if (acao=="add" and alvo not in atuais) or (acao=="remove" and outro in atuais):
                    weni(sess,"contact_actions",post={"contacts":[uid],"action":acao,"group":grupo})
            c=contato(sess,uid)
            if not c or decisao(c)!=v or membros(c).intersection(ids.values())!={alvo}:
                db.execute("update lgpd_pendente set retomar=now()+interval '10 minutes' where uid=%s",(u,))
                continue
            confirmados+=1
        db.execute("delete from lgpd_pendente where uid=%s",(u,))
    saldo=db.execute("select count(*) from lgpd_pendente").fetchone()[0]
    return dict(estado="parcial" if saldo else "concluida",pendencias=saldo,
                aguardando_decisao=aguardando,confirmados=confirmados,previstos=previstos)
@app.get("/saude")
def saude():return {"segmento":"PET","ambiente":AMBIENTE}
@app.post("/v1/{rotina}")
def executar(rotina:str,authorization:str=Header(""),x_n8n_execution_id:str=Header("")):
    if not hmac.compare_digest(authorization,"Bearer "+segredo("orquestrador")):
        raise HTTPException(401)
    if rotina not in {"incremental","noturno","lgpd"}:
        raise HTTPException(404)
    if not x_n8n_execution_id or len(x_n8n_execution_id)>90:
        raise HTTPException(422)
    pedidos = rotina != "lgpd"
    with psycopg.connect(segredo("dsn"), autocommit=pedidos) as db:
        try:
            if pedidos:
                return executar_pedidos(db, rotina, x_n8n_execution_id)
            trava = db.execute(
                "SELECT pg_try_advisory_xact_lock(hashtext(current_database()),hashtext('pet-grupos'))"
            ).fetchone()
            if not trava or not trava[0]:
                raise HTTPException(409, "Rotina em execução")
            anterior = recibo(db, rotina, x_n8n_execution_id)
            if anterior is not None:
                return anterior
            with sessao() as sess:
                resultado = sincronizar(db, sess)
            return registrar(db, rotina, x_n8n_execution_id, resultado)
        except (requests.RequestException, RuntimeError, ValueError, KeyError):
            raise HTTPException(503, "Fonte PET indisponível") from None
