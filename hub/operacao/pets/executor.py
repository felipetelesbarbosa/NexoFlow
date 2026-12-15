"""Executor privado PET. O n8n aciona leituras e sincronização de consentimento."""
import hmac
import json
import os
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from time import sleep
from urllib.parse import parse_qs, urlparse
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import psycopg
import requests
from fastapi import FastAPI, Header, HTTPException
from leitura_diaria import ler_dia
from psycopg.types.json import Jsonb

from order_history import digest, empty_history_envelope, identity, normalize_order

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


def conferir_fila_legada(controle, legado, geracao_progresso):
    erro = HTTPException(503, "Controle PET divergente da fila legada")

    def mesmo_instante(a, b):
        try:
            anterior = datetime.fromisoformat(a)
            atual = datetime.fromisoformat(b)
            return (
                anterior.tzinfo is not None
                and atual.tzinfo is not None
                and anterior == atual
            )
        except (TypeError, ValueError, OverflowError):
            return False

    if "migracao_repasses" in controle and not isinstance(
        controle.get("fila_embutida"), bool
    ):
        raise erro
    if controle.get("fila_embutida", legado is not None) is not (legado is not None):
        raise erro
    if controle.get("geracao_no_progresso") and geracao_progresso != controle.get(
        "geracao"
    ):
        raise erro
    if legado is None:
        return
    if (
        not isinstance(legado, dict)
        or ("origem" in legado) != ("origem_legada" in controle)
        or legado.get("origem") != controle.get("origem_legada")
        or type(legado.get("tentativas")) is not int
        or any(legado.get(k) != controle.get(k) for k in ("id", "tentativas"))
        or not mesmo_instante(
            legado.get("primeira_observacao"), controle.get("primeira_observacao")
        )
    ):
        raise erro
    if controle.get("geracao_embutida", True):
        if legado.get("geracao") != controle.get("geracao"):
            raise erro
    elif "geracao" in legado:
        raise erro
    if "geracao_embutida" in controle:
        origem = controle.get("origem_noturno")
        consumido = controle.get("noturno_consumido")
        repasse = controle.get("repasse", {})
        if (
            not isinstance(repasse, dict)
            or legado.get("noturno") != origem
            or legado.get("noturno_consumido") != consumido
            or repasse.get("execucao") != (origem if origem != consumido else None)
            or not mesmo_instante(legado.get("reler_em"), controle.get("reler_em"))
        ):
            raise erro
    for campo, prazo in (("repasse", "instante"), ("espera", "retomar_em")):
        anterior, atual = legado.get(campo), controle.get(campo)
        if campo == "repasse" and controle.get("fila_instalada"):
            # A fila instalada representa a prioridade somente pelo par de execuções.
            if anterior is not None:
                raise erro
            continue
        if anterior is None and atual is None:
            continue
        if not isinstance(anterior, dict) or not isinstance(atual, dict):
            raise erro
        if any(anterior.get(k) != v for k, v in atual.items() if k != prazo):
            raise erro
        if not mesmo_instante(anterior.get(prazo), atual.get(prazo)):
            raise erro


def data_comprovada(dia, pedido, oid, segmento, emissao):
    if pedido != oid or segmento != "PET" or not isinstance(emissao, str):
        return None
    try:
        instante = datetime.fromisoformat(emissao)
        if instante.tzinfo and instante.astimezone(ZONE).date() == dia:
            return instante.isoformat()
    except (ValueError, OverflowError):
        pass
    return None


def assinatura_posicoes(dia, controle, progresso, versoes, registros):
    if not progresso or not progresso["lidos"]:
        return None
    itens = []
    for pos, oid in sorted(progresso["lidos"].items()):
        if not oid or identity(oid) != oid:
            return None
        if oid in registros:
            linha = registros[oid]
            if not isinstance(linha, dict):
                return None
            data = data_comprovada(
                dia, oid, linha.get("id"), linha.get("segment"), linha.get("date")
            )
            titular = linha.get("owner")
            conteudo = digest(linha)
        elif oid in versoes and versoes[oid][0] == dia:
            titular, data, conteudo = versoes[oid][2:]
        else:
            return None
        if not data or not titular:
            return None
        itens.append((pos, oid, titular, data, conteudo))
    return digest(
        [
            "PET",
            "pedido-integral-v2",
            AMBIENTE,
            str(dia),
            controle["id"],
            controle["geracao"],
            progresso["primeiro"],
            progresso["total"],
            itens,
        ]
    )


def prova_anterior(db, dia, controle, progresso, versoes):
    prova = controle.get("prova_posicoes")
    if not isinstance(prova, dict) or prova.get("rotina") not in (
        "incremental",
        "noturno",
    ):
        return False
    if not isinstance(prova.get("execucao"), str) or not prova["execucao"].strip():
        return False
    assinatura = assinatura_posicoes(dia, controle, progresso, versoes, {})
    if not assinatura or assinatura != prova.get("sha256"):
        return False
    origem = recibo(db, prova["rotina"], prova["execucao"])
    if not isinstance(origem, dict) or not isinstance(origem.get("dias"), dict):
        return False
    if any(
        origem.get(k) != v
        for k, v in (
            ("segmento", "PET"),
            ("ambiente", AMBIENTE),
            ("rotina", prova["rotina"]),
            ("execucao", prova["execucao"]),
        )
    ):
        return False
    janela = origem["dias"].get(str(dia))
    return (
        isinstance(janela, dict)
        and janela.get("fechado") is False
        and janela.get("conferido_ate_o_corte") is False
        and janela.get("tentativas") == controle["tentativas"]
        and janela.get("id") == controle["id"]
        and janela.get("geracao") == controle["geracao"]
        and janela.get("prova_posicoes") == prova
        and janela.get("lidos") == len(progresso["lidos"])
        and janela.get("informados") == progresso["total"]
    )


LIMITE_EXTRAS = 2


def corte_pedidos(db, hoje, noturno, recebidos=()):
    obrigatorios = [hoje - timedelta(days=1), hoje] if noturno else [hoje]
    # A prioridade de uma janela fora das duas vagas também pode mudar o corte.
    fila = {}
    for dia, atualizado, controle, versao, fechado, legado, geracao in db.execute(
        """SELECT dia,atualizado,controle_pet,xmin::text,fechado,
                  progresso->'_nf_fila',progresso->'geracao'
           FROM janelas WHERE NOT fechado OR dia=ANY(%s) ORDER BY atualizado,dia""",
        (obrigatorios,),
    ):
        if controle is not None and not isinstance(controle, dict):
            raise HTTPException(503, "Controle PET incompatível")
        if not fechado:
            conferir_fila_legada(controle or {}, legado, geracao)
        fila[dia] = (atualizado, controle or {}, versao, fechado)

    def prioridade(dia):
        _, controle, _, _ = fila[dia]
        if controle.get("espera"):
            return (0,)
        if not noturno and (repasse := controle.get("repasse")):
            return (1, repasse["instante"], repasse["ordem"])
        # A ordenação estável mantém a antiguidade da última tentativa no desempate.
        return (2,)

    extras = [d for d in fila if d not in obrigatorios]
    dias = obrigatorios + sorted(extras, key=prioridade)[:LIMITE_EXTRAS]
    dias.sort(key=lambda d: not (d in fila and fila[d][1].get("espera")))
    progressos = dict(
        db.execute("SELECT dia,progresso FROM janelas WHERE dia=ANY(%s)", (dias,))
    )
    # xmin serve apenas para comparar versões durante esta coleta. Na segunda
    # leitura, inclua também IDs que possam já estar registrados em outra data.
    # A mesma representação canônica cobre também valores, estado, itens e frete.
    # Só a assinatura do conjunto é gravada no controle e no recibo.
    versoes = {}
    for pedido, dia, versao, registro in db.execute(
        """SELECT pedido,dia,xmin::text,registro FROM pedidos
           WHERE dia=ANY(%s) OR pedido=ANY(%s)""",
        (dias, list(recebidos)),
    ):
        linha = registro if isinstance(registro, dict) else {}
        versoes[pedido] = (
            dia,
            versao,
            identity(linha.get("owner")),
            data_comprovada(dia, pedido, linha.get("id"), linha.get("segment"), linha.get("date")),
            digest(linha),
        )
    comprovados = {
        dia
        for dia, progresso in progressos.items()
        if progresso and prova_anterior(db, dia, fila[dia][1], progresso, versoes)
    }
    return dias, fila, progressos, versoes, comprovados


def prazo_429(valor):
    agora = datetime.now(ZONE)
    valor = (valor or "").strip()
    try:
        if valor.isascii() and valor.isdecimal():
            return agora + timedelta(seconds=int(valor))
        instante = parsedate_to_datetime(valor)
        if instante.tzinfo is not None:
            return max(agora, instante.astimezone(ZONE))
    except (TypeError, ValueError, OverflowError):
        pass
    return agora + timedelta(seconds=60)


def ler_janela_pedidos(sess, dia, hoje, anteriores, versoes, *, comprovado=False):
    from time import monotonic

    stamp = str(dia)
    registros = {}
    pendentes = set()
    divergentes = set()
    espera = None
    fim = monotonic() + 24
    chamadas = 0
    falhas = []
    motivo = classe = ""

    def relatar(etapa, limite, pagina, status):
        falhas.append(
            dict(
                rota="GET pedidos/pet",
                etapa=etapa,
                motivo=motivo,
                classe=classe,
                http=status or None,
                pagina=pagina,
                limite=limite,
            )
        )

    def ler(q, p):
        nonlocal chamadas, espera, motivo, classe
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
        except requests.RequestException as erro:
            motivo = "FALHA_TRANSPORTE"
            classe = next(
                tipo.__name__
                for tipo in (
                    requests.ReadTimeout,
                    requests.ConnectTimeout,
                    requests.Timeout,
                    requests.ConnectionError,
                    requests.RequestException,
                )
                if isinstance(erro, tipo)
            )
            return 0, None

        codigo = r.status_code
        motivo, classe = "PAGINA_INCOMPLETA", "ValueError"
        if codigo == 429:
            espera = dict(
                segmento="PET",
                dia=stamp,
                limite=q.limit,
                pagina=p,
                retomar_em=prazo_429(r.headers.get("Retry-After")).isoformat(),
            )
            motivo, classe = "LIMITE_ORIGEM", "HTTPError"
            return codigo, None
        if codigo != 200:
            dados = empty_history_envelope(codigo, r.text, p, q.limit)
            if dados is None:
                motivo, classe = "ORIGEM_HTTP", "HTTPError"
            return codigo, dados
        try:
            return codigo, r.json()
        except ValueError as erro:
            motivo = "JSON_INVALIDO"
            classe = (
                "JSONDecodeError"
                if isinstance(
                    erro, (requests.exceptions.JSONDecodeError, json.JSONDecodeError)
                )
                else "ValueError"
            )
            return codigo, None

    titulares_ancora = {}

    def observar_ancora(oid, raw, herdada):
        titular = identity(raw["capa"].get("codCliente"))
        anterior = versoes[oid][2] if oid in versoes else None
        observado = registros.get(oid, {}).get("owner")
        if not titular:
            pendentes.add(oid)
        elif any(
            t and t != titular for t in (anterior, observado, titulares_ancora.get(oid))
        ):
            divergentes.add(oid)
        elif herdada and anterior and not comprovado:
            # O controle inicial já é uma leitura oficial da posição zero.
            aceitar(oid, raw)
        titulares_ancora[oid] = titular
        if oid in pendentes or oid in divergentes:
            registros.pop(oid, None)

    def aceitar(oid, raw):
        record = normalize_order(raw, "PET", datetime.now(ZONE))
        if record["id"] != oid or record["segment"] != "PET":
            raise ValueError("pedido divergente")
        if oid in versoes and versoes[oid][0] != dia:
            raise HTTPException(409, "Pedido PET com datas divergentes")
        titular = versoes[oid][2] if oid in versoes else None
        if not record["owner"]:
            pendentes.add(oid)
        elif (titular and titular != record["owner"]) or (
            oid in titulares_ancora and titulares_ancora[oid] != record["owner"]
        ):
            divergentes.add(oid)
        elif not record["date"]:
            pendentes.add(oid)
        elif oid not in pendentes and oid not in divergentes:
            registros[oid] = record

    invalidacoes = []
    progresso, ok = ler_dia(
        "PET",
        stamp,
        anteriores,
        ler,
        aceitar,
        lambda: monotonic() < fim and chamadas < 24,
        relatar=relatar,
        invalidar=invalidacoes.append,
        comprovado=comprovado,
        observar_ancora=observar_ancora,
    )
    # Se a âncora ou a contagem mudou, a página pertence a outro recorte.
    if progresso is None:
        registros.clear()
    else:
        lidos = progresso["lidos"]
        if len(lidos) != len(set(lidos.values())):
            registros.clear()
            progresso, ok = None, False
        else:
            # Uma posição já presente em um checkpoint legado também pode
            # não ter titular confirmado. Mantenha as demais posições.
            for pos, oid in list(lidos.items()):
                if oid not in registros and oid not in divergentes:
                    if (
                        oid not in versoes
                        or not versoes[oid][2]
                        or versoes[oid][0] != dia
                    ):
                        pendentes.add(oid)
                if oid in pendentes or oid in divergentes:
                    del lidos[pos]
                    progresso["fila"].append([1, int(pos) + 1])
                    ok = False
    resumo = {
        "informados": progresso["total"] if progresso else None,
        "lidos": len(progresso["lidos"]) if progresso else 0,
        "conferido_ate_o_corte": ok,
        "fechado": ok and dia < hoje,
        "titulares_pendentes": len(pendentes),
        "titulares_divergentes": len(divergentes),
        "falhas": falhas,
    }
    if invalidacoes:
        resumo["motivo_releitura"] = invalidacoes[0]
    mudou = bool(invalidacoes) or (
        anteriores is not None
        and anteriores["total"] is not None
        and progresso is not anteriores
    )
    return resumo, progresso, registros, espera, mudou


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


@contextmanager
def trava_pedidos(db, ocupado):
    # A conexão direta é exclusiva da rodada até a liberação da trava.
    conferir_sessao(db)
    if not db.execute(
        "SELECT pg_try_advisory_lock(hashtext(current_database()),hashtext('pet-pedidos'))"
    ).fetchone()[0]:
        raise ocupado

    try:
        yield
    finally:
        # Aguarde a liberação antes de responder. A conexão também é fechada
        # pelo chamador, inclusive se houver perda de comunicação com o banco.
        if not db.closed:
            db.execute(
                "SELECT pg_advisory_unlock(hashtext(current_database()),hashtext('pet-pedidos'))"
            )


def executar_pedidos(db, rotina, execucao):
    with trava_pedidos(db, HTTPException(409, "Rotina em execução")):
        resultado = coletar_pedidos(db, rotina, execucao, permitir_espera=rotina == "incremental")
    if not isinstance(resultado, timedelta):
        return resultado
    # Sem transação nem trava. Uma única espera, seguida de uma leitura nova
    # do recibo, do prazo da fonte, das gerações e das prioridades consumidas.
    sleep(resultado.total_seconds())
    with trava_pedidos(db, HTTPException(409, "Rotina em execução")):
        return coletar_pedidos(db, rotina, execucao, espera=resultado)


def iniciar_controle(instante, rotina, execucao):
    return {
        "id": uuid4().hex,
        "geracao": uuid4().hex,
        "origem": f"{rotina}:{execucao}",
        "primeira_observacao": instante.isoformat(),
        "tentativas": 0,
    }


def preparar_retomada(anterior, controle):
    if not anterior:
        return None
    progresso = deepcopy(anterior)
    progresso.pop("_nf_fila", None)
    espera = controle.get("espera")
    if espera:
        interrompida = [espera["limite"], espera["pagina"]]
        if interrompida in progresso["fila"]:
            progresso["fila"].remove(interrompida)
            progresso["fila"].insert(0, interrompida)
    return progresso


def atualizar_fila_legada(progresso, anterior, controle):
    controle["fila_embutida"] = False
    controle.pop("fila_instalada", None)
    if controle["conferido_ate_o_corte"]:
        controle.pop("geracao_no_progresso", None)
        return None
    legado = dict((anterior or {}).get("_nf_fila", {}))
    if progresso is None:
        if not legado and not controle.get("repasse") and not controle.get("espera"):
            controle.pop("geracao_no_progresso", None)
            return None
        # Sem âncora confirmada, forçar nova amostra mesmo na volta de versão.
        progresso = dict(total=None, primeiro=None, lidos={}, fila=[])
    controle["fila_embutida"] = True
    if controle.get("geracao_no_progresso"):
        progresso["geracao"] = controle["geracao"]
    if "geracao_embutida" in controle:
        controle["geracao_embutida"] = True
        if "origem_noturno" in controle:
            legado["noturno"] = controle["origem_noturno"]
        if "espera" in controle:
            controle["reler_em"] = controle["espera"]["retomar_em"]
    for chave in (
        "noturno_consumido",
        "reler_em",
        "id",
        "geracao",
        "tentativas",
        "primeira_observacao",
        "origem_noturno",
        "repasse",
        "espera",
        "reaberta_de",
        "conferido_ate_o_corte",
    ):
        if chave in controle:
            legado[chave] = controle[chave]
        else:
            legado.pop(chave, None)
    progresso["_nf_fila"] = legado
    return progresso


def verificar_posicoes_gravadas(db, fechamentos, controles):
    for dia, progresso in sorted(fechamentos.items()):
        if not progresso or not progresso["lidos"]:
            continue
        registros = dict(
            db.execute(
                """SELECT pedido,registro FROM pedidos
                   WHERE dia=%s AND pedido=ANY(%s) ORDER BY pedido FOR SHARE""",
                (dia, list(progresso["lidos"].values())),
            )
        )
        controle = controles[dia]
        prova = controle.get("prova_posicoes") or {}
        assinatura = assinatura_posicoes(dia, controle, progresso, {}, registros)
        if not assinatura or assinatura != prova.get("sha256"):
            raise HTTPException(409, "Conteúdo comercial PET divergente na confirmação")


def coletar_pedidos(db, rotina, execucao, *, permitir_espera=False, espera=timedelta()):
    espera_us = espera // timedelta(microseconds=1)
    agora = datetime.now(ZONE)
    hoje = agora.date()
    noturno = rotina == "noturno"
    with db.transaction():
        anterior = recibo(db, rotina, execucao)
        if anterior is not None:
            return anterior
        if not db.execute(
            """SELECT EXISTS(SELECT FROM pg_attribute WHERE attrelid=to_regclass('janelas')
               AND attname='controle_pet' AND atttypid='jsonb'::regtype
               AND NOT attisdropped AND NOT attnotnull)"""
        ).fetchone()[0]:
            raise HTTPException(503, "Esquema de controle PET ausente ou incompatível")
        corte = corte_pedidos(db, hoje, noturno)

    dias, fila, anteriores, versoes, comprovados = corte
    controles = {}
    novas = set()
    for dia, (atualizado, controle, _, fechado) in fila.items():
        if controle.get("sem_identidade") is True:
            if (
                fechado
                or set(controle)
                != {
                    "sem_identidade",
                    "migracao_repasses",
                    "fila_embutida",
                    "atualizado_legado",
                }
                or controle["fila_embutida"]
                or atualizado.astimezone(ZONE).isoformat()
                != controle["atualizado_legado"]
            ):
                raise HTTPException(503, "Cadastro de janela PET divergente")
            novas.add(dia)
            controles[dia] = controle
            continue
        if not fechado and (
            not controle.get("id")
            or not controle.get("geracao")
            or type(controle.get("tentativas")) is not int
            or controle["tentativas"] < 0
        ):
            raise HTTPException(503, "Migração dos repasses PET pendente")
        controles[dia] = (
            dict(controle) if controle else iniciar_controle(agora, rotina, execucao)
        )
    resumos, progressos, pedidos = {}, {}, {}
    fechamentos = {}
    encaminhadas, recebidas = [], []
    # A cota pertence à fonte pedidos/PET. Uma janela diferente também
    # precisa aguardar. O prazo sempre prevalece sobre a cadência.
    prazo = max(
        (
            datetime.fromisoformat(limite)
            for c in controles.values()
            for limite in (c.get("reler_em"), c.get("espera", {}).get("retomar_em"))
            if limite
        ),
        default=agora,
    )
    if permitir_espera and agora < prazo <= agora + timedelta(seconds=1):
        return prazo - agora
    bloqueado = prazo > agora
    motivo_espera = "http_429"
    if bloqueado and not any(c.get("espera") for c in controles.values()):
        motivo_espera = "reler_em"
    if not bloqueado:
        for dia in novas:
            controles[dia] = iniciar_controle(agora, rotina, execucao)
    with sessao() as sess:
        for ordem, dia in enumerate(dias):
            if bloqueado:
                break
            controle = controles.get(dia) or iniciar_controle(agora, rotina, execucao)
            geracao_anterior = controle["geracao"]
            progresso = preparar_retomada(anteriores.get(dia), controle)
            resumo, progresso, registros, espera, mudou = ler_janela_pedidos(
                sess, dia, hoje, progresso, versoes, comprovado=dia in comprovados
            )
            if (
                controle.get("conferido_ate_o_corte")
                and not resumo["conferido_ate_o_corte"]
            ):
                controle = dict(
                    iniciar_controle(agora, rotina, execucao),
                    reaberta_de=controle["id"],
                )
            if mudou:
                resumo["geracao_invalidada"] = geracao_anterior
                controle["geracao"] = uuid4().hex
            if controle.get("primeira_observacao") is None:
                controle["primeira_observacao"] = agora.isoformat()
            controle["tentativas"] += 1
            controle["conferido_ate_o_corte"] = resumo["conferido_ate_o_corte"]
            controle.pop("espera", None)
            if espera:
                controle["espera"] = dict(espera, geracao=controle["geracao"])
                prazo = datetime.fromisoformat(espera["retomar_em"])
                bloqueado = True
            if noturno and not resumo["conferido_ate_o_corte"]:
                repasse = controle.setdefault(
                    "repasse",
                    dict(execucao=execucao, instante=agora.isoformat(), ordem=ordem),
                )
                controle["origem_noturno"] = repasse["execucao"]
                encaminhadas.append(controle["id"])
            else:
                repasse = controle.pop("repasse", None)
                if repasse and not noturno:
                    # Receber consome a prioridade uma vez, mesmo em caso de falha.
                    recebidas.append(controle["id"])
                    if "geracao_embutida" in controle:
                        controle["noturno_consumido"] = repasse["execucao"]
            controle.pop("prova_posicoes", None)
            # Sem recibo anterior válido, assinar apenas o que a rodada leu.
            assinatura = assinatura_posicoes(
                dia,
                controle,
                progresso,
                versoes if dia in comprovados else {},
                registros,
            )
            if assinatura:
                controle["prova_posicoes"] = dict(
                    rotina=rotina, execucao=execucao, sha256=assinatura
                )
            if resumo["conferido_ate_o_corte"]:
                # O mapa final não vai para a fila, mas ainda é necessário para
                # confirmar a persistência do último lote dentro da transação.
                fechamentos[dia] = progresso
            progressos[dia] = atualizar_fila_legada(
                progresso, anteriores.get(dia), controle
            )
            controles[dia] = controle
            resumos[str(dia)] = {**resumo, **controle}
            # A origem legada é parte da prova privada de integridade da fila.
            resumos[str(dia)].pop("origem_legada", None)
            for oid, registro in registros.items():
                if oid in pedidos:
                    raise HTTPException(409, "Pedido PET com datas divergentes")
                pedidos[oid] = (dia, registro)

    # Se o 429 atingir a primeira janela, preserve também uma data obrigatória
    # ainda ausente do banco. Um adiamento não conta como leitura ou recebimento.
    for dia in dias:
        if dia not in controles:
            controles[dia] = iniciar_controle(agora, rotina, execucao)
            progressos[dia] = None
    adiadas = {
        str(dia): dict(
            id=c.get("id"), motivo=motivo_espera if dia in dias else "limite_janelas"
        )
        for dia, c in controles.items()
        if str(dia) not in resumos
    }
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
        # Compare o conteúdo efetivamente persistido antes de fechar. Bloqueie só
        # os pedidos comprovados e apenas até o commit, sem chamada HTTP sob trava.
        verificar_posicoes_gravadas(db, fechamentos, controles)
        # Inscrição de datas sem identidade anterior. A inscrição não é tentativa
        # e não altera o horário usado para ordenar a fila.
        if resumos:
            for dia in sorted(novas.difference(progressos)):
                db.execute(
                    "UPDATE janelas SET controle_pet=%s WHERE dia=%s",
                    (Jsonb(controles[dia]), dia),
                )
        for dia in sorted(progressos):
            progresso = progressos[dia]
            db.execute(
                """INSERT INTO janelas(dia,progresso,fechado,atualizado,controle_pet)
                   VALUES(%s,%s,%s,now(),%s) ON CONFLICT(dia) DO UPDATE SET
                   progresso=excluded.progresso,fechado=excluded.fechado,atualizado=now(),
                   controle_pet=excluded.controle_pet""",
                (
                    dia,
                    Jsonb(progresso) if progresso else None,
                    resumos.get(str(dia), {}).get("fechado", False),
                    Jsonb(controles[dia]),
                ),
            )
        completo = not bloqueado and all(
            d["conferido_ate_o_corte"] for d in resumos.values()
        )
        return registrar(
            db,
            rotina,
            execucao,
            {
                "dias": resumos,
                "selecao": {
                    "instante_belem": agora.isoformat(),
                    "limite_extras": LIMITE_EXTRAS,
                    "janelas_selecionadas": len(dias),
                    "janelas_lidas": len(resumos),
                    "espera_planejada_us": espera_us,
                },
                "corte": agora.isoformat(),
                "estado": "concluida" if completo else "parcial",
                "encaminhadas_ao_incremental": encaminhadas,
                "recebidas_do_noturno": recebidas,
                "adiadas": adiadas,
                "retomar_em": prazo.isoformat() if bloqueado else None,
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
