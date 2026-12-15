"""Confere e migra repasses PET em uma cópia de homologação já preparada."""

import argparse
import json
from datetime import datetime
from hashlib import sha256
from itertools import pairwise
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

ZONE = ZoneInfo("America/Belem")
MAXIMO_POR_PAGINA = 500  # Mesmo limite de HistoryQuery no leitor de pedidos.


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


def texto(valor):
    return isinstance(valor, str) and bool(valor.strip())


def validar_posicoes(progresso):
    if progresso is None:
        return
    fila, lidos, total = progresso["fila"], progresso["lidos"], progresso["total"]
    exigir(isinstance(fila, list) and isinstance(lidos, dict), "Progresso inválido")
    if total is None:
        exigir(not fila and not lidos and progresso["primeiro"] is None, "Sem âncora")
        return
    exigir(
        type(total) is int
        and total >= 0
        and (texto(progresso["primeiro"]) if total else progresso["primeiro"] == "")
        and all(texto(oid) for oid in lidos.values())
        and len(set(lidos.values())) == len(lidos)
        and all(
            (pos == "0") == (oid == progresso["primeiro"]) for pos, oid in lidos.items()
        ),
        "Âncora ou posições lidas incompatíveis",
    )
    # O leitor indexa lidos a partir de zero e páginas a partir de um.
    intervalos = []
    for chave in lidos:
        pos = int(chave)
        exigir(str(pos) == chave and pos >= 0, "Posição lida inválida")
        intervalos.append((pos, pos + 1))
    for par in fila:
        exigir(
            isinstance(par, list)
            and len(par) == 2
            and all(type(n) is int and n > 0 for n in par)
            and par[0] <= MAXIMO_POR_PAGINA,
            "Par de limite e página não comprovado",
        )
        limite, pagina = par
        intervalos.append(((pagina - 1) * limite, min(total, pagina * limite)))
    cursor = 0
    for inicio, fim in sorted(intervalos):
        exigir(cursor == inicio < fim, "Lacuna ou sobreposição na fila")
        cursor = fim
    exigir(cursor == total, "Fila incompleta")


def repasse_embutido(r):
    exigir(
        isinstance(r, dict)
        and texto(r.get("execucao"))
        and type(r.get("ordem")) is int
        and r["ordem"] >= 0,
        "Origem do repasse incompatível",
    )
    return dict(
        execucao=r["execucao"], ordem=r["ordem"], instante=instante(r["instante"])
    )


def eventos_do_recibo(rotina, execucao, recibo, agora):
    """Normaliza só as provas de fila, sem copiar campos auxiliares para o controle."""
    dias = recibo["dias"]
    exigir(
        isinstance(dias, dict)
        and texto(execucao)
        and recibo["segmento"] == "PET"
        and recibo["ambiente"] == "homologacao"
        and recibo["rotina"] == rotina
        and recibo["execucao"] == execucao,
        "Identidade do recibo divergente",
    )
    leitura = instante(recibo["leitura"])
    exigir(leitura <= agora, "Confirmação futura")
    noturno = rotina == "noturno"
    instalado = "fila" in recibo
    fonte = recibo["fila"] if instalado else recibo
    envio = "encaminhadas" if instalado else "encaminhadas_ao_incremental"
    retorno = "recebidas_do_noturno"
    exigir(
        isinstance(fonte, dict)
        and (
            not instalado
            or not {"encaminhadas_ao_incremental", retorno}.intersection(recibo)
        )
        and not fonte.get(retorno if noturno else envio),
        "Formatos de recibo conflitantes",
    )
    lista = fonte.get(envio if noturno else retorno)
    if not isinstance(lista, list):
        raise ValueError("Recibo sem identificação dos repasses")
    marcadas = {}
    ids = set()
    for ordem, item in enumerate(lista):
        if instalado:
            exigir(
                isinstance(item, dict)
                and texto(item.get("noturno"))
                and texto(item.get("id"))
                and "origem" in item
                and texto(item.get("primeira_observacao")),
                "Elemento da fila incompatível",
            )
            dia, oid = item["dia"], item["id"]
            exigir(dia in dias, "Repasse sem janela diária")
        else:
            oid = item
            candidatas = [d for d, j in dias.items() if j.get("id") == oid]
            exigir(texto(oid) and len(candidatas) == 1, "ID sem janela inequívoca")
            dia, item = candidatas[0], {}
        exigir(oid not in ids and dia not in marcadas, "Repasse ambíguo")
        ids.add(oid)
        marcadas[dia] = (ordem, item)

    for dia, janela in dias.items():
        ordem, item = marcadas.get(dia, (None, {}))
        for chave in (
            "id",
            "geracao",
            "tentativas",
            "origem",
            "noturno",
            "fechado",
            "conferido_ate_o_corte",
        ):
            if chave in item and chave in janela:
                exigir(item[chave] == janela[chave], "Divergência entre fila e dia")
        if "primeira_observacao" in item and "primeira_observacao" in janela:
            exigir(
                instante(item["primeira_observacao"])
                == instante(janela["primeira_observacao"]),
                "Primeira observação divergente",
            )
        dados = {**janela, **item}
        origem = dados.get("noturno", dados.get("origem_noturno"))
        # A confirmação é posterior à escrita. Exigir um corte da mesma
        # execução, sem tolerância arbitrária nem usar a data de envio anterior.
        corte = instante(recibo.get("corte", leitura))
        if "repasse" in dados:
            repasse = repasse_embutido(dados["repasse"])
            exigir(
                noturno and ordem is not None and origem in (None, repasse["execucao"]),
                "Repasse diário divergente",
            )
            origem = repasse["execucao"]
            if origem == execucao and "corte" not in recibo:
                corte = repasse["instante"]
        exigir(corte <= leitura, "Confirmação anterior ao corte")
        consultas = dados.get("consultas")
        if "consultas" in dados:
            exigir(type(consultas) is int and consultas >= 0, "Consultas inválidas")
        if consultas == 0 or dia in recibo.get("adiadas", {}):
            exigir(ordem is None and not consultas, "Repasse em dia adiado")
            continue
        yield (
            dia,
            dict(
                corte=corte,
                leitura=leitura,
                rotina=rotina,
                execucao=execucao,
                ordem=ordem,
                origem=origem,
                dados=dados,
            ),
        )


def formato_recibo(rotina, recibo):
    if "fila" in recibo:
        fila = recibo["fila"]
        exigir(
            isinstance(fila, dict)
            and not {
                "encaminhadas_ao_incremental",
                "recebidas_do_noturno",
            }.intersection(recibo),
            "Formato da fila inválido",
        )
        chave = "encaminhadas" if rotina == "noturno" else "recebidas_do_noturno"
        formato = "fila"
    else:
        fila = recibo
        chave = (
            "encaminhadas_ao_incremental"
            if rotina == "noturno"
            else "recebidas_do_noturno"
        )
        formato = "raiz"
    if chave not in fila:
        return "sem_lista_" + rotina
    exigir(isinstance(fila[chave], list), "Lista de repasses corrompida")
    return formato


def ler_recibos(db, dias, *, diagnostico=None):
    historico = {dia: [] for dia in dias}
    # A revisão inclui também os adiamentos e as tentativas sem repasse.
    fontes = db.execute("""SELECT rotina,execucao,resultado FROM recibos
        WHERE rotina IN ('noturno','incremental') ORDER BY rotina,execucao""").fetchall()
    agora = (
        db.execute("SELECT transaction_timestamp()")
        .fetchone()[0]
        .astimezone(ZONE)
        .isoformat()
    )
    formatos = dict(sem_lista_incremental=0, sem_lista_noturno=0, raiz=0, fila=0)
    afetadas = set()
    por_id = {}
    for rotina, execucao, recibo in fontes:
        exigir(isinstance(recibo, dict), "Recibo inválido")
        formato = formato_recibo(rotina, recibo)
        formatos[formato] += 1
        if formato.startswith("sem_lista_"):
            # Falta de contrato nunca é evidência de ausência de repasse.
            chaves = recibo.get("dias")
            escopo = (
                isinstance(chaves, dict)
                and bool(chaves)
                and all(
                    isinstance(k, str) and len(k) == 10 and k[4] == k[7] == "-"
                    for k in chaves
                )
            )
            if escopo:
                try:
                    escopo = all(
                        datetime.strptime(k, "%Y-%m-%d").date().isoformat() == k
                        for k in chaves
                    )
                except ValueError:
                    escopo = False
            afetadas.update(dias.intersection(chaves) if escopo else dias)
            continue
        exigir(isinstance(recibo.get("dias"), dict), "Recibo sem dias")
        for dia, evento in eventos_do_recibo(rotina, execucao, recibo, agora):
            oid = evento["dados"].get("id")
            if oid is not None:
                exigir(
                    texto(oid) and por_id.setdefault(oid, dia) == dia,
                    "ID em outra data",
                )
            if dia in historico:
                historico[dia].append(evento)
    if diagnostico is not None:
        diagnostico.update(
            formatos_recibos=formatos, janelas_sem_prova_de_repasses=len(afetadas)
        )
    else:
        exigir(not afetadas, "Recibo sem lista afeta janela do mapa")
    return fontes, historico


def ordem_recebimento(dia, controle, espera, total_envio, envio, recebimento):
    # O executor retoma primeiro uma interrupção por 429 comprovada no
    # recibo anterior. Depois vem o dia obrigatório e a ordem do Noturno.
    if espera is not None:
        exigir(
            isinstance(espera, dict)
            and espera.get("segmento") == "PET"
            and espera.get("dia") == dia
            and espera.get("geracao") == controle["geracao"]
            and all(
                type(espera.get(k)) is int and espera[k] > 0
                for k in ("limite", "pagina")
            )
            and espera["limite"] <= MAXIMO_POR_PAGINA
            and (
                (espera["limite"], espera["pagina"]) == (1, 1)
                or (
                    type(total_envio) is int
                    and (espera["pagina"] - 1) * espera["limite"] < total_envio
                )
            )
            and envio["instante"]
            <= instante(espera["retomar_em"])
            <= recebimento["corte"],
            "Interrupção sem prova ou prazo ainda vigente",
        )
    return (
        recebimento["ordem"],
        espera is None,
        dia != recebimento["corte"][:10],
        envio["ordem"],
    )


def reconstruir(dia, eventos, controle, fila, recebimentos):
    """Uma tentativa Incremental consome a prioridade mesmo sem baixa."""
    pendente = consumido = anterior = espera = total_envio = None
    tentativas = 0
    for evento in sorted(eventos, key=lambda e: e["corte"]):
        dados = evento["dados"]
        leitura = evento["corte"]
        if leitura < controle["primeira_observacao"]:
            exigir(dados.get("id") != controle["id"], "Histórico anterior à janela")
            continue
        exigir(leitura <= controle["atualizado_legado"], "Corte posterior à janela")
        exigir(
            anterior is None or anterior < leitura,
            "Execuções simultâneas sem ordem comprovada",
        )
        anterior = evento["leitura"]
        exigir(
            dados.get("id", controle["id"]) == controle["id"]
            and dados.get("geracao", controle["geracao"]) == controle["geracao"]
            and dados.get("fechado") is False
            and not dados.get("conferido_ate_o_corte"),
            "Janela, baixa ou geração divergente",
        )
        if "primeira_observacao" in dados:
            exigir(
                instante(dados["primeira_observacao"])
                == controle["primeira_observacao"],
                "Primeira observação divergente",
            )
        # Uma rodada com várias páginas é uma única tentativa. Uma contagem
        # explícita fixa o novo mínimo mesmo se a próxima rodada a omitir.
        minimo = tentativas + 1
        tentativas = dados.get("tentativas", minimo)
        exigir(
            type(tentativas) is int and minimo <= tentativas <= controle["tentativas"],
            "Tentativas divergentes",
        )
        if "noturno" in dados:
            exigir(
                dados.get("origem") == fila.get("origem"), "Origem da fila divergente"
            )
        ordem, origem = evento["ordem"], evento["origem"]
        if evento["rotina"] == "incremental":
            exigir(
                (ordem is not None) == (pendente is not None),
                "Recebimento sem envio ou consumo sem recibo",
            )
            if pendente:
                exigir(
                    origem in (None, pendente["execucao"]),
                    "Recebimento de outra origem",
                )
                consumido = pendente["execucao"]
                recebimentos.setdefault((consumido, evento["execucao"]), []).append(
                    ordem_recebimento(
                        dia, controle, espera, total_envio, pendente, evento
                    )
                )
                pendente = None
        elif ordem is not None:
            espera = dados.get("espera")
            total_envio = dados.get("informados")
            if pendente:
                exigir(origem == pendente["execucao"], "Novo envio antes do consumo")
                continue
            exigir(origem in (None, evento["execucao"]), "Envio de outra origem")
            pendente = dict(execucao=evento["execucao"], instante=leitura, ordem=ordem)
            if "repasse" in dados:
                pendente["detalhe"] = repasse_embutido(dados["repasse"])
    return pendente, consumido


def traduzir(dia, progresso, atualizado, entrada, eventos, recebimentos):
    original = progresso
    progresso = progresso or {}
    fila = progresso.get("_nf_fila", {})
    embutida = "_nf_fila" in progresso
    exigir(
        isinstance(fila, dict) and (not embutida or fila), "Controle legado inválido"
    )
    exigir("geracao_invalidada" not in fila, "Geração invalidada pela origem")
    validar_posicoes(original)
    controle: dict[str, object] = dict(
        atualizado_legado=atualizado, fila_embutida=embutida
    )
    if "origem" in fila:
        exigir(fila["origem"] is None or texto(fila["origem"]), "Origem inválida")
        controle["origem_legada"] = fila["origem"]
    if entrada is not None:
        exigir(
            set(entrada)
            == {"id", "geracao", "noturno", "primeira_observacao", "tentativas", "fila"}
            and texto(entrada["noturno"])
            and entrada["fila"]
            and entrada["fila"] == progresso["fila"]
            and all(type(n) is int for par in entrada["fila"] for n in par),
            "Mapa ou posições divergentes",
        )
    if not embutida and entrada is None:
        # A identidade nasce somente no executor, ao inscrever uma janela nova.
        exigir(
            (
                not progresso
                or (
                    set(progresso) == {"total", "primeiro", "lidos", "fila"}
                    and not progresso["fila"]
                )
            )
            and not any(
                e["ordem"] is not None or not e["dados"].get("conferido_ate_o_corte")
                for e in eventos
            ),
            "Janela sem controle nem identidade comprovada",
        )
        return dict(controle, sem_identidade=True), None

    base = fila if embutida else entrada
    if not isinstance(base, dict):
        raise ValueError("Controle legado ausente")
    exigir(
        texto(base.get("id"))
        and type(base.get("tentativas")) is int
        and base["tentativas"] >= int(entrada is not None)
        and base.get("segmento", "PET") == "PET"
        and base.get("dia", dia) == dia
        and base.get("ambiente", "homologacao") == "homologacao",
        "Controle legado incompatível",
    )
    primeira = instante(base["primeira_observacao"])
    exigir(primeira <= atualizado, "Cronologia divergente")
    # Uma geração declarada apenas no mapa não constitui prova.
    provas = [fila, progresso] + [
        e["dados"] for e in eventos if e["dados"].get("id") == base["id"]
    ]
    geracoes = [p["geracao"] for p in provas if "geracao" in p]
    exigir(
        geracoes and all(texto(g) and g == geracoes[0] for g in geracoes),
        "Geração ausente ou divergente",
    )
    if not embutida:
        exigir(
            any(
                p.get("id") == base["id"]
                and p.get("tentativas") == base["tentativas"]
                and "primeira_observacao" in p
                and instante(p["primeira_observacao"]) == primeira
                for p in provas
            ),
            "Tentativas e primeira observação sem prova",
        )
    if "geracao" in progresso:
        controle["geracao_no_progresso"] = True
    controle.update(
        id=base["id"],
        geracao=geracoes[0],
        tentativas=base["tentativas"],
        primeira_observacao=primeira,
        origem="legado",
    )
    pendente, consumido = reconstruir(dia, eventos, controle, fila, recebimentos)
    exigir((pendente is not None) == (entrada is not None), "Prioridade divergente")

    instalado = bool({"noturno", "noturno_consumido", "reler_em"}.intersection(fila))
    if instalado:
        exigir(
            not {"repasse", "espera"}.intersection(fila)
            and "reler_em" in fila
            and "origem" in fila,
            "Formatos de controle conflitantes",
        )
        controle["reler_em"] = instante(fila["reler_em"])
        controle["fila_instalada"] = True
        controle["geracao_embutida"] = "geracao" in fila
        exigir(
            fila.get("noturno") == (pendente["execucao"] if pendente else consumido)
            and fila.get("noturno_consumido") == consumido,
            "Origem ou consumo instalado divergente",
        )
        if consumido:
            controle["noturno_consumido"] = consumido
    elif embutida:
        exigir(
            "geracao" in fila and ("repasse" in fila) == (pendente is not None),
            "Fila embutida divergente",
        )
    if consumido:
        controle["origem_noturno"] = consumido
    ordem = None
    if pendente:
        if not isinstance(entrada, dict):
            raise ValueError("Repasse sem mapa")
        origem = pendente["execucao"]
        exigir(
            all(controle[k] == entrada[k] for k in ("id", "geracao", "tentativas"))
            and type(entrada["tentativas"]) is int
            and primeira == instante(entrada["primeira_observacao"])
            and entrada["noturno"] == origem
            and fila.get("origem_noturno", origem) == origem,
            "Mapa divergente da fila",
        )
        ordem = pendente["ordem"]
        detalhe = pendente.pop("detalhe", None)
        prioridade = (
            repasse_embutido(fila["repasse"])
            if "repasse" in fila
            else detalhe or pendente
        )
        exigir(
            prioridade["execucao"] == origem
            and primeira <= prioridade["instante"] <= pendente["instante"]
            and (detalhe is None or detalhe == prioridade),
            "Cronologia ou repasse divergente",
        )
        controle.update(
            origem=f"noturno:{origem}", origem_noturno=origem, repasse=prioridade
        )
    if "espera" in fila:
        e = fila["espera"]
        exigir(
            isinstance(e, dict)
            and e.get("segmento") == "PET"
            and e.get("dia") == dia
            and e.get("geracao") == controle["geracao"]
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
            geracao=controle["geracao"],
            limite=e["limite"],
            pagina=e["pagina"],
            retomar_em=instante(e["retomar_em"]),
        )
    return controle, ordem


def controles_legados(db, mapa):
    exigir(
        type(mapa.get("conferir_ordem_legada", False)) is bool
        and set(mapa) - {"conferir_ordem_legada"}
        == {"segmento", "ambiente", "repasses", "sem_repasse"}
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
    usados = {
        c["id"] for d, (_, _, c) in abertas.items() if d not in dias and "id" in c
    }
    fontes, historico = ler_recibos(db, dias)
    previstos, ordens, recebimentos = {}, {}, {}
    contagens = dict(
        posicoes_com_prioridade=0,
        leituras_pendentes=0,
        leituras_pendentes_repasses=0,
        posicoes_a_revalidar=0,
        janelas_sem_total=0,
    )
    for dia in sorted(dias):
        progresso, atualizado, _ = abertas[dia]
        controle, ordem = traduzir(
            dia, progresso, atualizado, repasses.get(dia), historico[dia], recebimentos
        )
        if not progresso or progresso["total"] is None:
            contagens["janelas_sem_total"] += 1
        else:
            # Sem recibo de posições, só a âncora é conferida nos controles.
            contagens["posicoes_a_revalidar"] += len(progresso["lidos"].keys() - {"0"})
            faltam = progresso["total"] - len(progresso["lidos"])
            contagens["leituras_pendentes"] += faltam
            if "origem_noturno" in controle:
                contagens["leituras_pendentes_repasses"] += faltam
        if "id" in controle:
            exigir(controle["id"] not in usados, "ID de janela em conflito")
            usados.add(controle["id"])
        if ordem is not None:
            repasse = controle["repasse"]
            ordens.setdefault(repasse["execucao"], []).append(
                (ordem, repasse["ordem"], repasse["instante"])
            )
            contagens["posicoes_com_prioridade"] += len(progresso["fila"])
        previstos[dia] = controle
    contagens["lotes_invertidos"] = 0
    for (envio, recepcao), grupo in recebimentos.items():
        grupo.sort()
        if all(a[1:] < b[1:] for a, b in pairwise(grupo)):
            continue
        exigir(
            mapa.get("conferir_ordem_legada") is True,
            "Ordem de recebimento divergente do envio",
        )
        originais = {(r, e): d.get("fila", {}) for r, e, d in fontes}
        enviados = originais["noturno", envio].get("encaminhadas", [])
        recebidos = originais["incremental", recepcao].get("recebidas_do_noturno", [])
        exigir(
            len(grupo) == len(enviados) == len(recebidos),
            "Lote parcial ou sem comprovante",
        )
        for i, item in enumerate(recebidos):
            c = previstos.get(item["dia"], {})
            exigir(
                item in enviados
                and c.get("fila_instalada")
                and c.get("id") == item["id"]
                and c.get("noturno_consumido") == item["noturno"] == envio
                and "repasse" not in c,
                "Consumo legado não comprovado",
            )
            c["ordens_legadas"] = dict(envio=enviados.index(item), consumo=i)
        contagens["lotes_invertidos"] += 1
    for grupo in ordens.values():
        # A data ocupa posição absoluta na rodada e relativa na lista filtrada.
        grupo.sort()
        exigir(
            all(a[1] < b[1] and a[2] == b[2] for a, b in pairwise(grupo)),
            "Ordem relativa do repasse divergente",
        )
    return abertas, previstos, fontes, contagens


def destino(db):
    banco, esquema = db.execute(
        "SELECT pg_catalog.current_database(),pg_catalog.current_schema()"
    ).fetchone()
    exigir(
        (banco == "nexoflow_datastudio_homologacao" and esquema == "pet_coleta")
        or (
            banco == "nexoflow_hub_hml" and esquema and esquema.startswith("pet_test_")
        ),
        "Destino de homologação não confirmado",
    )
    db.execute(
        sql.SQL("SET LOCAL search_path TO pg_catalog,{},pg_temp").format(
            sql.Identifier(esquema)
        )
    )
    # A prova precisa vir de tabelas persistentes do mesmo esquema. Uma cópia
    # temporária na sessão ou linhas invisíveis invalidariam a assinatura.
    for nome in ("janelas", "recibos", "pedidos"):
        exigir(
            db.execute(
                """SELECT EXISTS(SELECT FROM pg_class c
            JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname=%s AND c.relname=%s AND c.oid=to_regclass(%s)
              AND c.relkind='r' AND c.relpersistence='p'
              AND NOT row_security_active(c.oid)
              AND NOT EXISTS(SELECT FROM pg_class t WHERE t.relnamespace=pg_my_temp_schema()
                             AND t.relname=c.relname))""",
                (esquema, nome, nome),
            ).fetchone()[0],
            "Tabela ausente, temporária ou com leitura parcial",
        )
    return banco, esquema


def estado_coluna(db):
    coluna = db.execute("""SELECT atttypid='jsonb'::regtype AND NOT attnotnull
          AND attgenerated='' AND NOT atthasdef FROM pg_attribute
          WHERE attrelid='janelas'::regclass AND attname='controle_pet'
          AND NOT attisdropped""").fetchone()
    return "ausente" if not coluna else ("compativel" if coluna[0] else "incompativel")


def diagnosticar(db):
    """Prévia em leitura antes do mapa e da criação de controle_pet na cópia."""
    with db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        destino(db)
        estado = estado_coluna(db)
        faltam = []
        for tabela, permissoes in (
            ("janelas", ("SELECT", "INSERT", "UPDATE")),
            ("pedidos", ("SELECT", "INSERT", "UPDATE")),
            ("recibos", ("SELECT", "INSERT")),
        ):
            for permissao in permissoes:
                if not db.execute(
                    "SELECT has_table_privilege(%s::regclass,%s::text)",
                    (tabela, permissao),
                ).fetchone()[0]:
                    faltam.append(tabela + "." + permissao)
        resultado: dict[str, object] = dict(
            controle_pet=estado,
            permissoes_executor=not faltam,
            permissoes_ausentes=faltam,
            pronto_para_conferir=False,
        )
        if any(f.endswith(".SELECT") for f in faltam):
            return resultado
        abertas = dict(
            db.execute(
                "SELECT dia::text,progresso FROM janelas WHERE NOT fechado"
            ).fetchall()
        )
        _, historico = ler_recibos(db, set(abertas), diagnostico=resultado)
        comprovadas = pendentes = sem_id = 0
        for dia, valor in abertas.items():
            progresso = valor or {}
            fila = progresso.get("_nf_fila", {})
            oid = fila.get("id")
            provas = [progresso, fila]
            if not texto(oid):
                sem_id += 1
                # Uma janela com trabalho pendente não pode perder a identidade.
                if progresso.get("fila") or fila:
                    pendentes += 1
                continue
            provas.extend(
                e["dados"] for e in historico[dia] if e["dados"].get("id") == oid
            )
            geracoes = [p["geracao"] for p in provas if "geracao" in p]
            if "geracao_invalidada" not in fila and geracoes and all(
                texto(g) and g == geracoes[0] for g in geracoes
            ):
                comprovadas += 1
            else:
                pendentes += 1
        resultado.update(
            janelas_abertas=len(abertas),
            com_geracao_comprovada=comprovadas,
            geracao_pendente=pendentes,
            sem_identidade=sem_id,
            pronto_para_conferir=bool(abertas)
            and not pendentes
            and not resultado["janelas_sem_prova_de_repasses"]
            and estado == "compativel",
        )
        return resultado


def migrar(db, mapa, *, aplicar=None, reverter=None):
    exigir(aplicar is None or reverter is None, "Operações incompatíveis")
    gravar = aplicar is not None or reverter is not None
    with db.transaction():
        if not gravar:
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        banco, esquema = destino(db)
        exigir(
            estado_coluna(db) == "compativel",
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
        abertas, previstos, fontes, contagens = controles_legados(db, mapa)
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
            **contagens,
        )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn-arquivo", type=Path, required=True)
    parser.add_argument("--mapa", type=Path)
    modo = parser.add_mutually_exclusive_group(required=True)
    modo.add_argument("--diagnosticar", action="store_true")
    modo.add_argument("--conferir", action="store_true")
    modo.add_argument("--aplicar", metavar="SHA256")
    modo.add_argument("--reverter", metavar="SHA256")
    args = parser.parse_args(argv)
    if args.diagnosticar == (args.mapa is not None):
        parser.error("Use --diagnosticar sem mapa ou forneça --mapa para a migração.")
    try:
        with psycopg.connect(
            args.dsn_arquivo.read_text().strip(), autocommit=True
        ) as db:
            if args.diagnosticar:
                resultado = diagnosticar(db)
                print(json.dumps(resultado))
                return (
                    0
                    if resultado["pronto_para_conferir"]
                    and resultado["permissoes_executor"]
                    else 2
                )
            mapa = json.loads(
                args.mapa.read_text(encoding="utf-8"), object_pairs_hook=sem_duplicatas
            )
            resultado = migrar(db, mapa, aplicar=args.aplicar, reverter=args.reverter)
        print(json.dumps(resultado))
        return 0
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        OverflowError,
        psycopg.Error,
    ):
        print(
            "Migração PET bloqueada. Confira destino, esquema, trava, mapa, recibos e revisão."
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
