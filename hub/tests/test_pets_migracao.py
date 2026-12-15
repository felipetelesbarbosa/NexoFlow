"""Migração de prioridades em PostgreSQL temporário, sem consulta externa."""

import json

import psycopg
import pytest
from fastapi import HTTPException
from operacao.pets.migrar_repasses import main, migrar
from operacao.pets.provisionar import SQL_PRONTIDAO_JANELAS
from psycopg.types.json import Jsonb
from test_pets_executor import clock as clock_fixture
from test_pets_executor import page, response
from test_pets_executor import pet as pet_fixture

pet = pet_fixture
clock = clock_fixture


@pytest.fixture
def legado(pet):
    janelas = {}
    for dia, tentativas, tamanho in [(12, 25, 2), (7, 22, 1)]:
        data = f"2026-12-{dia:02d}"
        janelas[data] = dict(
            id=f"legado-{dia}",
            geracao=f"geracao-{dia}",
            primeira_observacao="2026-12-11T14:37:00-03:00"
            if dia == 7
            else "2026-12-13T00:10:00-03:00",
            tentativas=tentativas,
            noturno="origem",
            fila=[[1, i + 1] for i in range(tamanho)],
        )
        pet.observer.execute(
            """INSERT INTO janelas(dia,progresso,fechado,atualizado)
               VALUES(%s,%s,false,'2026-12-13 06:00-03')""",
            (
                data,
                Jsonb(
                    dict(
                        total=tamanho,
                        primeiro=str(dia),
                        lidos={},
                        fila=janelas[data]["fila"],
                    )
                ),
            ),
        )
    pet.observer.execute("""
        INSERT INTO janelas(dia,progresso,fechado,atualizado)
        VALUES('2026-12-04',NULL,false,'2026-12-11 06:00-03'),
              ('2026-12-09',NULL,false,'2026-12-11 07:00-03'),
              ('2026-12-08',NULL,true,'2026-12-11 08:00-03')
    """)
    recibo = dict(
        ambiente="homologacao",
        segmento="PET",
        rotina="noturno",
        execucao="origem",
        leitura="2026-12-13T00:10:02-03:00",
        encaminhadas_ao_incremental=["legado-12", "legado-7"],
        dias={
            d: dict(
                id=j["id"],
                geracao=j["geracao"],
                fechado=False,
                primeira_observacao=j["primeira_observacao"],
                tentativas=j["tentativas"],
            )
            for d, j in janelas.items()
        },
    )
    pet.observer.execute(
        "INSERT INTO recibos VALUES ('noturno','origem',%s)", (Jsonb(recibo),)
    )
    return dict(
        segmento="PET",
        ambiente="homologacao",
        repasses=janelas,
        sem_repasse=["2026-12-04", "2026-12-09"],
    )


def test_ddl_sozinho_bloqueia_nova_coleta_sem_perder_recibo(pet, clock, legado):
    pet.session.get.side_effect = lambda url, **kw: response(kw["params"])
    assert pet.run("origem", "noturno")["encaminhadas_ao_incremental"] == [
        "legado-12",
        "legado-7",
    ]
    for route in ("incremental", "noturno"):
        with pytest.raises(HTTPException) as falha:
            pet.run("novo", route)
        assert falha.value.status_code == 503
    pet.session.get.assert_not_called()
    assert pet.observer.execute("SELECT count(*) FROM recibos").fetchone() == (1,)


def estado(db):
    return (
        db.execute(
            "SELECT dia,progresso,fechado,atualizado FROM janelas ORDER BY dia"
        ).fetchall(),
        db.execute("SELECT * FROM recibos ORDER BY rotina,execucao").fetchall(),
        db.execute("SELECT * FROM pedidos ORDER BY pedido").fetchall(),
    )


def controles(db):
    return db.execute(
        "SELECT dia,controle_pet,xmin::text FROM janelas ORDER BY dia"
    ).fetchall()


def test_transfere_dois_ids_tres_posicoes_sem_perder_prioridade(pet, clock, legado):
    db = pet.observer
    antes, anterior = estado(db), controles(db)
    with pytest.raises(psycopg.errors.RaiseException):
        db.execute(SQL_PRONTIDAO_JANELAS)
    plano = migrar(db, legado)
    assert not plano["aplicada"]
    assert (plano["janelas"], plano["repasses"], plano["posicoes_com_prioridade"]) == (
        4,
        2,
        3,
    )
    assert estado(db) == antes and controles(db) == anterior
    revisao = plano["sha256"]
    aprovado = migrar(db, legado, aplicar=revisao)
    db.execute(SQL_PRONTIDAO_JANELAS)
    assert aprovado == {**plano, "aplicada": True}
    gravados = controles(db)
    assert migrar(db, legado) == migrar(db, legado, aplicar=revisao) == aprovado
    assert controles(db) == gravados and estado(db) == antes
    assert db.execute("SELECT controle_pet FROM janelas WHERE fechado").fetchone() == (
        None,
    )
    chamadas = []

    def obter(url, *, params, **kwargs):
        dia = int(params["dataInicio"][-2:])
        chamadas.append((dia, params["limite"], params["pagina"]))
        if dia == 13:
            return response(params)
        return page(params, total=2 if dia == 12 else 1, base=dia)

    pet.session.get.side_effect = obter
    recibo = pet.run("depois")
    assert list(recibo["dias"]) == ["2026-12-13", "2026-12-12", "2026-12-07"]
    assert recibo["recebidas_do_noturno"] == ["legado-12", "legado-7"]
    assert chamadas[3:] == [
        (12, 1, 1),
        (12, 1, 1),
        (12, 1, 2),
        (12, 1, 1),
        (7, 1, 1),
        (7, 1, 1),
        (7, 1, 1),
    ]
    for data, original in legado["repasses"].items():
        atual = recibo["dias"][data]
        assert atual["id"] == original["id"] and atual["geracao"] == original["geracao"]
        assert atual["tentativas"] == original["tentativas"] + 1
        assert atual["primeira_observacao"] == original["primeira_observacao"]
        assert atual["origem_noturno"] == "origem" and atual["fechado"]
    assert pet.run("depois") == recibo
    assert db.execute("SELECT count(*) FROM pedidos").fetchone() == (4,)
    assert pet.run("origem", "noturno") == antes[1][0][2]
    depois = controles(db)
    for acao in ("aplicar", "reverter"):
        with pytest.raises(ValueError):
            migrar(db, legado, **{acao: revisao})
    assert controles(db) == depois


def test_reversao_antes_da_coleta_preserva_filas_e_bloqueia_ativacao(
    pet, legado, clock
):
    db = pet.observer
    antes = estado(db)
    plano = migrar(db, legado)
    revisao = plano["sha256"]
    migrar(db, legado, aplicar=revisao)
    assert migrar(db, legado, reverter=revisao) == plano
    assert migrar(db, legado, reverter=revisao) == plano
    assert all(c is None for _, c, _ in controles(db))
    assert estado(db) == antes
    with pytest.raises(HTTPException) as falha:
        pet.run()
    assert falha.value.status_code == 503
    pet.session.get.assert_not_called()


@pytest.mark.parametrize(
    "falha",
    [
        "falta",
        "id",
        "dia",
        "origem",
        "fila",
        "incompleta",
        "ambiente",
        "comum",
        "duplicada",
    ],
)
def test_mapa_nao_comprovado_nao_grava(pet, legado, falha):
    alvo = legado["repasses"]["2026-12-12"]
    if falha == "falta":
        legado["repasses"].pop("2026-12-07")
    elif falha == "id":
        alvo["id"] = "outro"
    elif falha == "dia":
        legado["repasses"]["2026-12-07"]["id"] = alvo["id"]
    elif falha == "origem":
        alvo["noturno"] = "ausente"
    elif falha == "fila":
        alvo["fila"].pop()
    elif falha == "incompleta":
        pet.observer.execute(
            "UPDATE recibos SET resultado = resultado - 'encaminhadas_ao_incremental'"
        )
    elif falha == "ambiente":
        legado["ambiente"] = "producao"
    elif falha == "comum":
        legado["repasses"].pop("2026-12-07")
        legado["sem_repasse"].append("2026-12-07")
    else:
        legado["sem_repasse"].append("2026-12-12")
    antes = controles(pet.observer)
    with pytest.raises((ValueError, KeyError)):
        migrar(pet.observer, legado)
    assert controles(pet.observer) == antes


@pytest.mark.parametrize("tabela", ["janelas", "recibos"])
def test_mudanca_depois_da_conferencia_bloqueia_aplicacao(pet, legado, tabela):
    db = pet.observer
    plano = migrar(db, legado)
    if tabela == "janelas":
        db.execute(
            "UPDATE janelas SET atualizado=atualizado+interval '1 second' WHERE dia='2026-12-12'"
        )
    else:
        db.execute("""UPDATE recibos SET resultado=resultado || '{"revisao":2}'""")
    antes = controles(db)
    with pytest.raises(ValueError, match="desatualizada"):
        migrar(db, legado, aplicar=plano["sha256"])
    assert controles(db) == antes


def test_reverte_todo_lote_em_falha_e_recusa_trava_ocupada(pet, legado):
    db = pet.observer
    chave = migrar(db, legado)["sha256"]
    with psycopg.connect("temporario", autocommit=True) as outra:
        outra.execute(
            "SELECT pg_advisory_lock(hashtext(current_database()),hashtext('pet-pedidos'))"
        )
        with pytest.raises(ValueError, match="andamento"):
            migrar(db, legado, aplicar=chave)
    db.execute(
        "ALTER TABLE janelas ADD CONSTRAINT falhar CHECK (dia <> '2026-12-12' OR controle_pet IS NULL)"
    )
    antes = controles(db)
    with pytest.raises(psycopg.errors.CheckViolation):
        migrar(db, legado, aplicar=chave)
    assert controles(db) == antes


def test_cli_conferencia_e_aplicacao_sem_expor_dados(pet, legado, tmp_path, capsys):
    arquivo = tmp_path / "mapa"
    dsn = tmp_path / "dsn"
    arquivo.write_text(json.dumps(legado))
    dsn.write_text("temporario")
    args = ["--mapa", str(arquivo), "--dsn-arquivo", str(dsn)]
    assert main([*args, "--conferir"]) == 0
    plano = json.loads(capsys.readouterr().out)
    assert main([*args, "--aplicar", plano["sha256"]]) == 0
    assert json.loads(capsys.readouterr().out)["aplicada"]
    arquivo.write_text('{"segmento":"PET","segmento":"FARMA"}')
    assert main([*args, "--conferir"]) == 1
    saida = capsys.readouterr().out
    assert "temporario" not in saida and "legado-" not in saida and "FARMA" not in saida


def test_coluna_ausente_retornara_503_antes_do_get(pet, clock):
    pet.observer.execute("ALTER TABLE janelas DROP COLUMN controle_pet")
    with pytest.raises(HTTPException) as falha:
        pet.run()
    assert falha.value.status_code == 503
    pet.session.get.assert_not_called()


def embutir(db, mapa):
    # Oito dias abertos, sete deles com controle embutido.
    for dia in (1, 2, 3, 5, 9):
        data = f"2026-12-{dia:02d}"
        if data not in mapa["sem_repasse"]:
            mapa["sem_repasse"].append(data)
        controle = dict(
            id=f"comum-{dia}",
            geracao="anterior",
            tentativas=9,
            primeira_observacao="2026-12-10T12:00:00-03:00",
        )
        db.execute(
            """INSERT INTO janelas(dia,progresso,fechado,atualizado)
               VALUES (%s,%s,false,'2026-12-11 12:00-03')
               ON CONFLICT(dia) DO UPDATE SET progresso=excluded.progresso""",
            (
                data,
                Jsonb(
                    dict(
                        total=1,
                        primeiro=str(dia),
                        fila=[[1, 1]],
                        lidos={},
                        _nf_fila=controle,
                    )
                ),
            ),
        )
    for ordem, (dia, item) in enumerate(mapa["repasses"].items()):
        controle = {
            k: item[k] for k in ("id", "geracao", "primeira_observacao", "tentativas")
        }
        controle["repasse"] = dict(
            execucao="origem", ordem=ordem, instante="2026-12-13T00:10:02-03:00"
        )
        controle["auxiliar"] = "privado-nao-divulgar"
        if ordem == 0:
            controle["espera"] = dict(
                segmento="PET",
                dia=dia,
                geracao=item["geracao"],
                pagina=2,
                limite=1,
                retomar_em="2026-12-13T10:01:30-03:00",
            )
        db.execute(
            "UPDATE janelas SET progresso=progresso || %s WHERE dia=%s",
            (Jsonb({"_nf_fila": controle}), dia),
        )


def test_fila_embutida_ida_volta_prazo_e_prioridade(pet, clock, legado):
    db = pet.observer
    embutir(db, legado)
    antes = estado(db)
    plano = migrar(db, legado)
    assert (plano["janelas"], plano["repasses"], plano["posicoes_com_prioridade"]) == (
        8,
        2,
        3,
    )
    chave = plano["sha256"]
    migrar(db, legado, aplicar=chave)
    assert estado(db) == antes
    assert db.execute("""SELECT count(*) FROM janelas WHERE NOT fechado AND
        controle_pet->>'id'=progresso->'_nf_fila'->>'id'""").fetchone() == (7,)
    migrar(db, legado, reverter=chave)
    assert estado(db) == antes
    migrar(db, legado, aplicar=chave)
    clock.elapsed = 89
    espera = pet.run("antes")
    assert (
        espera["retomar_em"] == "2026-12-13T10:01:30-03:00"
        and not espera["recebidas_do_noturno"]
    )
    pet.session.get.assert_not_called()
    clock.elapsed = 90
    calls = []

    def get(url, *, params, **kw):
        dia = int(params["dataInicio"][-2:])
        calls.append((dia, params["pagina"]))
        if len(calls) == 2:
            return response(params, status=500)
        if dia == 13:
            return response(params)
        return page(params, total=2 if dia == 12 else 1, base=dia)

    pet.session.get.side_effect = get
    resultado = pet.run("retomada")
    assert calls[:3] == [(12, 1), (12, 2), (12, 1)]
    assert resultado["recebidas_do_noturno"] == ["legado-12", "legado-7"]
    assert "privado-nao-divulgar" not in json.dumps(resultado)
    progresso, atual = db.execute(
        "SELECT progresso,controle_pet FROM janelas WHERE dia='2026-12-12'"
    ).fetchone()
    assert progresso["fila"] == [[1, 2]]
    retro = progresso["_nf_fila"]
    assert retro["auxiliar"] == "privado-nao-divulgar"
    assert "espera" not in retro and "repasse" not in retro
    assert retro["tentativas"] == atual["tentativas"] == 26
    assert retro["id"] == atual["id"] == "legado-12"
    assert resultado["dias"]["2026-12-12"]["falhas"][0]["etapa"] == "pagina"


def test_novo_429_atualiza_ambas_representacoes_na_mesma_transacao(pet, clock, legado):
    db = pet.observer
    embutir(db, legado)
    chave = migrar(db, legado)["sha256"]
    migrar(db, legado, aplicar=chave)
    clock.elapsed = 90

    def obter(url, *, params, **kwargs):
        if pet.session.get.call_count == 2:
            falha = response(params, status=429)
            falha.headers = {"Retry-After": "90"}
            return falha
        return page(params, total=2, base=12)

    pet.session.get.side_effect = obter
    novo = pet.run("429")
    assert novo["retomar_em"] == "2026-12-13T10:03:00-03:00"
    assert novo["recebidas_do_noturno"] == ["legado-12"]
    controle, retro = (
        db.execute("""SELECT controle_pet,progresso->'_nf_fila' FROM janelas
                                   WHERE dia='2026-12-12'""").fetchone()
    )
    assert controle["espera"] == retro["espera"]
    assert retro["espera"]["retomar_em"] == novo["retomar_em"]
    assert "repasse" not in retro and retro["id"] == controle["id"]
    clock.elapsed = 179
    assert pet.run("antes", "noturno")["retomar_em"] == novo["retomar_em"]
    assert pet.session.get.call_count == 2
    with pytest.raises(ValueError):
        migrar(db, legado, reverter=chave)


@pytest.mark.parametrize("campo", ["id", "geracao", "tentativas", "espera", "repasse"])
def test_fila_embutida_divergente_bloqueia_migracao(pet, legado, campo):
    db = pet.observer
    embutir(db, legado)
    db.execute(
        """UPDATE janelas SET progresso = jsonb_set(progresso, %s, '"incompativel"')
           WHERE dia = '2026-12-12'""",
        (["_nf_fila", campo],),
    )
    with pytest.raises(ValueError):
        migrar(db, legado)
    assert all(c is None for _, c, _ in controles(db))


def test_espera_alterada_por_leitor_anterior_bloqueia_antes_da_consulta(
    pet, clock, legado
):
    db = pet.observer
    embutir(db, legado)
    migrar(db, legado, aplicar=migrar(db, legado)["sha256"])
    db.execute("""UPDATE janelas SET progresso=jsonb_set(progresso,
                  '{_nf_fila,espera,retomar_em}','"2026-12-13T11:00:00-03:00"')
                  WHERE dia='2026-12-12'""")
    clock.elapsed = 90
    with pytest.raises(HTTPException) as falha:
        pet.run("mudou")
    assert falha.value.status_code == 503
    pet.session.get.assert_not_called()


def provas(db, mapa):
    envio = db.execute(
        "SELECT resultado FROM recibos WHERE rotina='noturno'"
    ).fetchone()[0]
    embutir(db, mapa)
    return envio


def receber(db, mapa, envio, *, conservar_prioridade=False):
    comprovante: dict = dict(
        envio,
        rotina="incremental",
        execucao="consumo",
        leitura="2026-12-13T00:37:00-03:00",
    )
    for dia, janela in comprovante["dias"].items():
        janela["tentativas"] += 1
        mapa["repasses"][dia]["tentativas"] += 1
        db.execute(
            """UPDATE janelas SET progresso=jsonb_set(progresso, '{_nf_fila,tentativas}', %s)
                      WHERE dia=%s""",
            (Jsonb(janela["tentativas"]), dia),
        )
    comprovante["recebidas_do_noturno"] = comprovante.pop("encaminhadas_ao_incremental")
    db.execute(
        "INSERT INTO recibos VALUES('incremental','consumo',%s)", (Jsonb(comprovante),)
    )
    if not conservar_prioridade:
        db.execute(
            "UPDATE janelas SET progresso=progresso #- '{_nf_fila,repasse}' WHERE dia IN ('2026-12-12','2026-12-07')"
        )
        mapa["sem_repasse"].extend(mapa["repasses"])
        mapa["repasses"].clear()


def test_recibo_parcial_consome_mesmo_com_prioridade_antiga(pet, legado):
    db = pet.observer
    envio = provas(db, legado)
    receber(db, legado, envio, conservar_prioridade=True)
    with pytest.raises(ValueError):
        migrar(db, legado)
    assert all(c is None for _, c, _ in controles(db))


def test_consumo_assinado_nao_reativa_e_somente_novo_noturno_repassa(
    pet, legado, clock
):
    db = pet.observer
    envio = provas(db, legado)
    receber(db, legado, envio)
    plano = migrar(db, legado)
    assert plano["repasses"] == 0
    db.execute(
        """UPDATE recibos SET resultado=resultado || '{"revisao": 2}' WHERE rotina='incremental'"""
    )
    with pytest.raises(ValueError):
        migrar(db, legado, aplicar=plano["sha256"])
    chave = migrar(db, legado)["sha256"]
    migrar(db, legado, aplicar=chave)
    migrar(db, legado, reverter=chave)
    migrar(db, legado, aplicar=chave)
    clock.elapsed = 90
    pet.session.get.side_effect = lambda url, **kw: response(kw["params"], status=500)
    rodada = pet.run("apos-consumo")
    assert not rodada["recebidas_do_noturno"]
    assert rodada["dias"]["2026-12-12"]["id"] == "legado-12"
    assert not rodada["dias"]["2026-12-12"]["fechado"]
    novo = pet.run("novo", "noturno")
    assert "legado-12" in novo["encaminhadas_ao_incremental"]
    assert "legado-12" in pet.run("segundo")["recebidas_do_noturno"]
    assert "legado-12" not in pet.run("terceiro")["recebidas_do_noturno"]
    with pytest.raises(ValueError):
        migrar(db, legado, reverter=chave)


@pytest.mark.parametrize("campo", ["removida", "primeira_observacao", "sem_fuso"])
def test_divergencia_isolada_na_fila_legada_impede_get(pet, legado, clock, campo):
    db = pet.observer
    provas(db, legado)
    migrar(db, legado, aplicar=migrar(db, legado)["sha256"])
    if campo == "removida":
        db.execute(
            "UPDATE janelas SET progresso=progresso - '_nf_fila' WHERE dia='2026-12-07'"
        )
    else:
        valor = (
            "2026-12-11T14:37:00"
            if campo == "sem_fuso"
            else "2026-12-11T14:37:01-03:00"
        )
        db.execute(
            """UPDATE janelas SET progresso=jsonb_set(progresso,'{_nf_fila,primeira_observacao}',%s)
           WHERE dia='2026-12-07'""",
            (Jsonb(valor),),
        )
    clock.elapsed = 90
    pet.session.get.side_effect = lambda url, **kw: response(kw["params"])
    with pytest.raises(HTTPException) as falha:
        pet.run()
    assert falha.value.status_code == 503
    pet.session.get.assert_not_called()


def test_ordem_relativa_no_recibo_com_datas_intercaladas(pet, legado):
    db = pet.observer
    envio = provas(db, legado)
    envio["dias"]["2026-12-08"] = dict(id="outro", fechado=False)
    envio["encaminhadas_ao_incremental"].insert(1, "outro")
    db.execute("UPDATE recibos SET resultado=%s", (Jsonb(envio),))
    db.execute("""UPDATE janelas SET progresso=jsonb_set(progresso,'{_nf_fila,repasse,ordem}',
           to_jsonb(CASE WHEN dia='2026-12-12' THEN 1 ELSE 3 END))
           WHERE dia IN ('2026-12-12','2026-12-07')""")
    assert migrar(db, legado)["repasses"] == 2
    envio["encaminhadas_ao_incremental"].reverse()
    db.execute("UPDATE recibos SET resultado=%s", (Jsonb(envio),))
    with pytest.raises(ValueError):
        migrar(db, legado)


def instalar_formato_observado(db, mapa, *, consumido, reenviar=False):
    # O recibo instalado não tem ID diário. A geração aqui é uma prova adicional
    # na cópia sintética, ausente na inspeção da instalação.
    envio = provas(db, mapa)
    fila = []
    for dia, dados in mapa["repasses"].items():
        fila.append(
            dict(
                id=dados["id"],
                dia=dia,
                noturno="origem",
                origem=None,
                primeira_observacao=dados["primeira_observacao"],
            )
        )
        envio["dias"][dia] = dict(
            fechado=False,
            conferido_ate_o_corte=False,
            consultas=2,
            alterados=0,
            informados=2,
            lidos=0,
            motivos=[],
        )
    envio.pop("encaminhadas_ao_incremental")
    envio["fila"] = dict(encaminhadas=fila, recebidas_do_noturno=[])
    db.execute("UPDATE recibos SET resultado=%s", (Jsonb(envio),))
    if consumido:
        retorno = dict(
            envio,
            rotina="incremental",
            execucao="consumo",
            leitura="2026-12-13T03:37:00Z",
            fila=dict(encaminhadas=[], recebidas_do_noturno=fila),
        )
        db.execute(
            "INSERT INTO recibos VALUES('incremental','consumo',%s)", (Jsonb(retorno),)
        )
    if reenviar:
        segundo = dict(
            envio,
            execucao="novo",
            leitura="2026-12-13T01:10:00-03:00",
            fila=dict(
                encaminhadas=[dict(i, noturno="novo") for i in fila],
                recebidas_do_noturno=[],
            ),
        )
        db.execute("INSERT INTO recibos VALUES('noturno','novo',%s)", (Jsonb(segundo),))
    for dia, progresso in db.execute(
        "SELECT dia::text,progresso FROM janelas WHERE progresso IS NOT NULL"
    ).fetchall():
        antiga = progresso["_nf_fila"]
        progresso["geracao"] = antiga.pop("geracao")
        antiga.update(origem=None, reler_em="2026-12-13T13:01:30Z")
        antiga.pop("espera", None)
        if antiga.pop("repasse", None):
            antiga["noturno"] = mapa["repasses"][dia]["noturno"] = (
                "novo" if reenviar else "origem"
            )
            if consumido:
                antiga["noturno_consumido"] = "origem"
        db.execute(
            "UPDATE janelas SET progresso=%s WHERE dia=%s", (Jsonb(progresso), dia)
        )
    if consumido and not reenviar:
        mapa["sem_repasse"].extend(mapa["repasses"])
        mapa["repasses"].clear()


@pytest.mark.parametrize(
    "consumido,reenviar", [(False, False), (True, False), (True, True)]
)
def test_formato_instalado_com_prova_externa_de_geracao(
    pet, legado, clock, consumido, reenviar
):
    db = pet.observer
    instalar_formato_observado(db, legado, consumido=consumido, reenviar=reenviar)
    antes = estado(db)
    plano = migrar(db, legado)
    pendente = not consumido or reenviar
    assert (plano["janelas"], plano["repasses"]) == (8, 2 if pendente else 0)
    chave = plano["sha256"]
    migrar(db, legado, aplicar=chave)
    primeiras = controles(db)
    migrar(db, legado, aplicar=chave)
    assert primeiras == controles(db)
    assert migrar(db, legado, reverter=chave) == plano
    assert estado(db) == antes
    migrar(db, legado, aplicar=chave)
    sem_id = db.execute(
        "SELECT controle_pet FROM janelas WHERE dia='2026-12-04'"
    ).fetchone()[0]
    assert sem_id["sem_identidade"] and "id" not in sem_id and "geracao" not in sem_id
    clock.elapsed = 89
    espera = pet.run("antes")
    assert espera["retomar_em"] == "2026-12-13T10:01:30-03:00"
    assert espera["adiadas"]["2026-12-13"]["motivo"] == "reler_em"
    pet.session.get.assert_not_called()
    clock.elapsed = 90
    pet.session.get.side_effect = lambda url, **kw: response(kw["params"], status=500)
    rodada = pet.run("retomar")
    assert rodada["recebidas_do_noturno"] == (
        ["legado-12", "legado-7"] if pendente else []
    )
    if pendente:
        atual, antigo = (
            db.execute("""SELECT controle_pet, progresso->'_nf_fila' FROM janelas
                                         WHERE dia='2026-12-12'""").fetchone()
        )
        assert antigo["id"] == atual["id"] == "legado-12"
        assert antigo["tentativas"] == atual["tentativas"] == 26
        assert antigo["noturno_consumido"] == ("novo" if reenviar else "origem")
        assert "repasse" not in atual and "repasse" not in antigo
    assert not pet.run("repetir")["recebidas_do_noturno"]
    depois = estado(db), controles(db)
    with pytest.raises(ValueError):
        migrar(db, legado, reverter=chave)
    assert (estado(db), controles(db)) == depois


@pytest.mark.parametrize(
    "falha",
    [
        "geracao",
        "ordem_inversa",
        "sem_fuso",
        "posicoes",
        "consumo",
        "empate",
        "recebimento_orfao",
    ],
)
def test_formato_instalado_sem_prova_impede_aplicacao(pet, legado, falha):
    db = pet.observer
    instalar_formato_observado(db, legado, consumido=True)
    if falha == "geracao":
        db.execute(
            "UPDATE janelas SET progresso=progresso - 'geracao' WHERE NOT fechado"
        )
    elif falha == "ordem_inversa":
        db.execute(
            """UPDATE recibos SET resultado=jsonb_set(resultado,'{leitura}','"2026-12-13T00:09:00-03:00"') WHERE rotina='incremental'"""
        )
    elif falha == "empate":
        db.execute(
            """UPDATE recibos SET resultado=jsonb_set(resultado,'{leitura}','"2026-12-13T03:10:02Z"') WHERE rotina='incremental'"""
        )
    elif falha == "sem_fuso":
        db.execute(
            """UPDATE janelas SET progresso=jsonb_set(progresso,'{_nf_fila,reler_em}','"2026-12-13T10:00:00"') WHERE dia='2026-12-12'"""
        )
    elif falha == "posicoes":
        db.execute(
            """UPDATE janelas SET progresso=jsonb_set(progresso,'{fila}','[[2,1],[1,2]]') WHERE dia='2026-12-12'"""
        )
    elif falha == "consumo":
        db.execute(
            """UPDATE janelas SET progresso=progresso #- '{_nf_fila,noturno_consumido}' WHERE dia='2026-12-12'"""
        )
    else:
        db.execute("DELETE FROM recibos WHERE rotina='noturno'")
    antes = estado(db), controles(db)
    with pytest.raises(ValueError):
        migrar(db, legado)
    assert (estado(db), controles(db)) == antes


@pytest.mark.parametrize(
    "prova", ["sem_recibo", "geracao_no_mapa", "tentativas_no_mapa", "primeira_no_mapa"]
)
def test_mapa_sozinho_nao_prova_identidade_ou_repasse(pet, legado, prova):
    db = pet.observer
    if prova == "sem_recibo":
        embutir(db, legado)
        db.execute("DELETE FROM recibos")
    else:
        campo = {
            "geracao_no_mapa": "geracao",
            "tentativas_no_mapa": "tentativas",
            "primeira_no_mapa": "primeira_observacao",
        }[prova]
        db.execute(
            "UPDATE recibos SET resultado=resultado #- %s",
            (["dias", "2026-12-12", campo],),
        )
    with pytest.raises(ValueError):
        migrar(db, legado)
    assert all(c is None for _, c, _ in controles(db))


@pytest.mark.parametrize(
    "chave", [["geracao"], ["_nf_fila", "reler_em"], ["_nf_fila", "noturno_consumido"]]
)
def test_perda_de_prova_instalada_bloqueia_antes_do_get(pet, legado, clock, chave):
    db = pet.observer
    instalar_formato_observado(db, legado, consumido=True)
    migrar(db, legado, aplicar=migrar(db, legado)["sha256"])
    db.execute(
        "UPDATE janelas SET progresso=progresso #- %s WHERE dia='2026-12-12'", (chave,)
    )
    clock.elapsed = 90
    pet.session.get.side_effect = lambda url, **kw: response(kw["params"])
    with pytest.raises(HTTPException) as falha:
        pet.run()
    assert falha.value.status_code == 503
    pet.session.get.assert_not_called()


def primeira_posicao(db, mapa, oid):
    mapa["repasses"]["2026-12-12"]["fila"] = [[1, 2]]
    db.execute(
        """UPDATE janelas SET progresso=progresso || %s WHERE dia='2026-12-12'""",
        (Jsonb(dict(fila=[[1, 2]], lidos={"0": oid})),),
    )


def test_ancora_rejeita_posicao_zero_antes_de_migrar(pet, legado):
    db = pet.observer
    primeira_posicao(db, legado, "99")
    antes = estado(db), controles(db)
    with pytest.raises(ValueError):
        migrar(db, legado)
    assert (estado(db), controles(db)) == antes


@pytest.mark.parametrize("alterar", [False, True])
def test_ancora_retomada_diaria_exige_posicao_zero_correta(pet, legado, clock, alterar):
    db = pet.observer
    primeira_posicao(db, legado, "12")
    migrar(db, legado, aplicar=migrar(db, legado)["sha256"])
    if alterar:
        primeira_posicao(db, legado, "99")
    db.execute(
        """INSERT INTO pedidos VALUES (%s, '2026-12-12', '{"owner":"12"}')""",
        ("99" if alterar else "12",),
    )
    anterior = pet.run("origem", "noturno")
    chamadas = []

    def obter(url, *, params, **kw):
        dia = int(params["dataInicio"][-2:])
        if dia == 12:
            chamadas.append((params["limite"], params["pagina"]))
            return page(params, total=2, base=12)
        return response(params)

    pet.session.get.side_effect = obter
    dia = "2026-12-12"
    primeiro = pet.run("retomar")
    resumo = primeiro["dias"][dia]
    if alterar:
        assert not resumo["fechado"] and not resumo["conferido_ate_o_corte"]
        assert resumo["geracao_invalidada"] == "geracao-12" != resumo["geracao"]
        assert resumo["motivo_releitura"] == "ANCORA_DIVERGENTE"
        assert chamadas == [(1, 1)]
        assert pet.run("retomar") == primeiro
        assert pet.run("origem", "noturno") == anterior
        assert dia in pet.run("sem-nova-prioridade")["adiadas"]
        resumo = pet.run("nova-geracao", "noturno")["dias"][dia]
        assert chamadas[1:] == [(1, 1), (8, 1), (1, 1)]
    else:
        assert chamadas == [(1, 1), (1, 2), (1, 1)]
    assert resumo["fechado"] and resumo["lidos"] == resumo["informados"] == 2
    assert db.execute(
        """SELECT count(*) FROM pedidos WHERE dia='2026-12-12' AND pedido IN ('12','13')"""
    ).fetchone() == (2,)


@pytest.mark.parametrize("tentativas", [0, 1, 2])
def test_minimo_de_tentativas_por_leitura_sem_contador(pet, legado, tentativas):
    db = pet.observer
    instalar_formato_observado(db, legado, consumido=True)
    db.execute(
        """UPDATE janelas SET progresso=jsonb_set(progresso,'{_nf_fila,tentativas}',%s) WHERE dia='2026-12-12'""",
        (Jsonb(tentativas),),
    )
    if tentativas < 2:
        with pytest.raises(ValueError):
            migrar(db, legado)
    else:
        assert migrar(db, legado)["repasses"] == 0


@pytest.mark.parametrize(
    "leitura", ["2026-12-13T06:00:00.000001-03:00", "2099-12-13T10:00:00-03:00"]
)
def test_corte_do_recebimento_nao_pode_suceder_atualizacao(pet, legado, leitura):
    db = pet.observer
    instalar_formato_observado(db, legado, consumido=True)
    db.execute(
        """UPDATE recibos SET resultado=jsonb_set(resultado,'{leitura}',%s) WHERE rotina='incremental'""",
        (Jsonb(leitura),),
    )
    with pytest.raises(ValueError):
        migrar(db, legado)


def inverter_recebimento(db):
    db.execute("""UPDATE recibos SET resultado=jsonb_set(resultado,'{fila,recebidas_do_noturno}',
            jsonb_build_array(resultado#>'{fila,recebidas_do_noturno,1}',resultado#>'{fila,recebidas_do_noturno,0}'))
            WHERE rotina='incremental'""")


def test_ordem_de_recebimento_invertida_exige_prioridade_comprovada(pet, legado):
    db = pet.observer
    instalar_formato_observado(db, legado, consumido=True)
    inverter_recebimento(db)
    with pytest.raises(ValueError):
        migrar(db, legado)
    espera = dict(
        segmento="PET",
        dia="2026-12-07",
        geracao="geracao-7",
        limite=1,
        pagina=1,
        retomar_em="2026-12-13T00:30:00-03:00",
    )
    db.execute(
        """UPDATE recibos SET resultado=jsonb_set(resultado,'{dias,2026-12-07,espera}',%s)
                  WHERE rotina='noturno'""",
        (Jsonb(espera),),
    )
    assert migrar(db, legado)["repasses"] == 0


def test_origem_alterada_isoladamente_impede_get(pet, legado, clock):
    db = pet.observer
    instalar_formato_observado(db, legado, consumido=True)
    migrar(db, legado, aplicar=migrar(db, legado)["sha256"])
    db.execute(
        """UPDATE janelas SET progresso=jsonb_set(progresso,'{_nf_fila,origem}','"outra"') WHERE dia='2026-12-07'"""
    )
    clock.elapsed = 90
    pet.session.get.side_effect = lambda url, **kw: response(kw["params"])
    with pytest.raises(HTTPException) as falha:
        pet.run()
    assert falha.value.status_code == 503
    pet.session.get.assert_not_called()


def test_consumo_nao_zera_leituras_pendentes(pet, legado):
    db = pet.observer
    envio = provas(db, legado)
    antes = migrar(db, legado)
    receber(db, legado, envio)
    depois = migrar(db, legado)
    assert antes["posicoes_com_prioridade"] == 3
    assert depois["posicoes_com_prioridade"] == 0
    assert (
        antes["leituras_pendentes_repasses"]
        == depois["leituras_pendentes_repasses"]
        == 3
    )
    assert antes["leituras_pendentes"] == depois["leituras_pendentes"] == 8
    assert antes["janelas_sem_total"] == depois["janelas_sem_total"] == 1


@pytest.mark.parametrize("n", [1, 2])
def test_adiamento_nao_aumenta_o_minimo_de_tentativas(pet, legado, n):
    db = pet.observer
    instalar_formato_observado(db, legado, consumido=True)
    db.execute(
        """UPDATE janelas SET progresso=jsonb_set(progresso, '{_nf_fila,tentativas}', %s)
                  WHERE dia='2026-12-12'""",
        (Jsonb(n),),
    )
    db.execute("""INSERT INTO recibos SELECT 'incremental','adiamento', resultado ||
                  '{"execucao":"adiamento","leitura":"2026-12-13T00:23:00-03:00",
                    "fila":{"recebidas_do_noturno":[]},"dias":{"2026-12-12":{"consultas":0}},
                    "adiadas":{"2026-12-12":{"motivo":"http_429"}}}'::jsonb
                  FROM recibos WHERE rotina='incremental'""")
    if n == 2:
        assert migrar(db, legado)["repasses"] == 0
    else:
        with pytest.raises(ValueError):
            migrar(db, legado)


def test_confirmacao_pode_suceder_a_gravacao_quando_o_corte_e_comprovado(pet, legado):
    db = pet.observer
    instalar_formato_observado(db, legado, consumido=True)
    db.execute("""UPDATE recibos SET resultado=resultado ||
                  '{"corte":"2026-12-13T05:59:59.999999-03:00",
                    "leitura":"2026-12-13T06:00:00.000001-03:00"}'::jsonb
                  WHERE rotina='incremental'""")
    chave = migrar(db, legado)["sha256"]
    migrar(db, legado, aplicar=chave)
    migrar(db, legado, reverter=chave)
    db.execute("""UPDATE recibos SET resultado=jsonb_set(resultado,'{leitura}', '"2099-12-13T06:00:00-03:00"')
                  WHERE rotina='incremental'""")
    with pytest.raises(ValueError):
        migrar(db, legado)


def test_nova_pagina_com_primeira_posicao_falsa_nao_grava_a_venda(pet, clock):
    db = pet.observer

    def obter(url, *, params, **kw):
        return page(params, total=2, base=99 if params["limite"] == 8 else 12)

    pet.session.get.side_effect = obter
    parcial = pet.run("pagina-errada")
    resumo = parcial["dias"]["2026-12-13"]
    assert (
        not resumo["conferido_ate_o_corte"]
        and resumo["motivo_releitura"] == "ANCORA_DIVERGENTE"
    )
    assert db.execute("SELECT count(*) FROM pedidos").fetchone() == (0,)
    pet.session.get.side_effect = lambda url, **kw: page(kw["params"], total=2, base=12)
    nova = pet.run("nova-pagina")
    assert nova["estado"] == "concluida"
    assert pet.run("pagina-errada") == parcial
    assert db.execute("SELECT pedido FROM pedidos ORDER BY pedido").fetchall() == [
        ("12",),
        ("13",),
    ]


def test_prazo_de_releitura_mantem_microssegundos(pet, legado, clock):
    db = pet.observer
    instalar_formato_observado(db, legado, consumido=False)
    db.execute("""UPDATE janelas SET progresso=jsonb_set(progresso,'{_nf_fila,reler_em}',
              '"2026-12-13T13:01:30.886329Z"') WHERE dia='2026-12-07'""")
    migrar(db, legado, aplicar=migrar(db, legado)["sha256"])
    clock.elapsed = 90.886328
    espera = pet.run("antecipada")
    assert espera["retomar_em"] == "2026-12-13T10:01:30.886329-03:00"
    pet.session.get.assert_not_called()
    clock.elapsed = 90.886329
    pet.session.get.side_effect = lambda url, **kw: response(kw["params"], status=500)
    assert pet.run("permitida")["recebidas_do_noturno"] == ["legado-12", "legado-7"]


def test_tentativa_sem_contador_soma_a_ultima_confirmada(pet, legado):
    db = pet.observer
    instalar_formato_observado(db, legado, consumido=True)
    db.execute("""UPDATE recibos SET resultado=jsonb_set(resultado,'{dias,2026-12-12,tentativas}',
                  '25') WHERE rotina='noturno'""")
    with pytest.raises(ValueError, match="Tentativas"):
        migrar(db, legado)
    db.execute("""UPDATE janelas SET progresso=jsonb_set(progresso,'{_nf_fila,tentativas}',
                  '26') WHERE dia='2026-12-12'""")
    assert migrar(db, legado)["repasses"] == 0


def test_origem_privada_fica_no_controle_e_fora_do_recibo(pet, legado, clock):
    db = pet.observer
    embutir(db, legado)
    db.execute("""UPDATE janelas SET progresso=jsonb_set(progresso,'{_nf_fila,origem}',
                 '"origem-ficticia"') WHERE dia='2026-12-12'""")
    migrar(db, legado, aplicar=migrar(db, legado)["sha256"])
    clock.elapsed = 90
    pet.session.get.side_effect = lambda url, **kw: response(kw["params"], status=500)
    rodada = pet.run("origem-privada")
    assert "origem-ficticia" not in json.dumps(rodada)
    assert db.execute("""SELECT controle_pet->>'origem_legada',progresso#>>'{_nf_fila,origem}'
                         FROM janelas WHERE dia='2026-12-12'""").fetchone() == (
        "origem-ficticia",
        "origem-ficticia",
    )


@pytest.mark.parametrize("oid", ["99", "13"])
def test_segunda_posicao_sem_prova_exige_releitura(pet, legado, clock, oid):
    db = pet.observer
    legado["repasses"]["2026-12-12"]["fila"] = [[1, 1]]
    db.execute(
        """UPDATE janelas SET progresso=progresso || %s WHERE dia='2026-12-12'""",
        (Jsonb(dict(fila=[[1, 1]], lidos={"1": oid})),),
    )
    db.execute(
        """INSERT INTO pedidos VALUES(%s,'2026-12-12','{"owner":"12"}')""", (oid,)
    )
    migrar(db, legado, aplicar=migrar(db, legado)["sha256"])
    chamadas = []

    def get(url, *, params, **kw):
        if params["dataInicio"] == "2026-12-12":
            chamadas.append((params["limite"], params["pagina"]))
            return page(params, total=2, base=12)
        return response(params)

    pet.session.get.side_effect = get
    primeiro = pet.run("primeiro-teste")
    janela = primeiro["dias"]["2026-12-12"]
    if oid == "99":
        assert not janela["fechado"]
        assert janela["motivo_releitura"] == "POSICAO_DIVERGENTE"
        assert janela["geracao_invalidada"] == "geracao-12"
        assert pet.run("primeiro-teste") == primeiro
        janela = pet.run("reler", "noturno")["dias"]["2026-12-12"]
    assert (1, 2) in chamadas
    assert janela["fechado"] and janela["lidos"] == janela["informados"] == 2
    assert db.execute(
        """SELECT count(*) FROM pedidos WHERE dia='2026-12-12' AND pedido IN ('12','13')"""
    ).fetchone() == (2,)


def test_titular_da_ancora_diverge_da_posicao_zero_herdada(pet, legado, clock):
    db = pet.observer
    primeira_posicao(db, legado, "12")
    db.execute("""INSERT INTO pedidos VALUES('12','2026-12-12','{"owner":"99"}')""")
    migrar(db, legado, aplicar=migrar(db, legado)["sha256"])

    def get(url, *, params, **kw):
        if params["dataInicio"] == "2026-12-12":
            return page(params, total=2, base=12)
        return response(params)

    pet.session.get.side_effect = get
    janela = pet.run("titular-conflitante")["dias"]["2026-12-12"]
    assert not janela["fechado"] and janela["titulares_divergentes"] == 1
    assert db.execute(
        "SELECT registro->>'owner' FROM pedidos WHERE pedido='12'"
    ).fetchone() == ("99",)


@pytest.mark.parametrize("limite,pagina", [(1, 999), (999, 999), (501, 1), (2, 2)])
def test_pagina_impossivel_nao_justifica_inversao_do_recebimento(
    pet, legado, limite, pagina
):
    db = pet.observer
    instalar_formato_observado(db, legado, consumido=True)
    inverter_recebimento(db)
    espera = dict(
        segmento="PET",
        dia="2026-12-07",
        geracao="geracao-7",
        limite=limite,
        pagina=pagina,
        retomar_em="2026-12-13T00:30:00-03:00",
    )
    db.execute(
        """UPDATE recibos SET resultado=jsonb_set(resultado,'{dias,2026-12-07,espera}',%s)
                  WHERE rotina='noturno'""",
        (Jsonb(espera),),
    )
    with pytest.raises(ValueError, match="Interrupção"):
        migrar(db, legado)


def test_heranca_em_blocos_respeita_orcamento_e_mantem_a_fila(pet, clock):
    db = pet.observer
    dia = "2026-12-13"
    total = 194
    progresso = dict(
        total=total,
        primeiro="100",
        lidos={str(i): str(100 + i) for i in range(1, total)},
        fila=[[1, 1]],
        _nf_fila=dict(
            id="anterior",
            geracao="registro",
            tentativas=1,
            primeira_observacao="2026-12-13T06:00:00-03:00",
        ),
    )
    db.execute(
        """INSERT INTO janelas(dia,progresso,fechado,atualizado)
                  VALUES (%s,%s,false,'2026-12-13 09:00-03')""",
        (dia, Jsonb(progresso)),
    )
    mapa = dict(segmento="PET", ambiente="homologacao", repasses={}, sem_repasse=[dia])
    plano = migrar(db, mapa)
    assert plano["posicoes_a_revalidar"] == total - 1
    migrar(db, mapa, aplicar=plano["sha256"])
    chamadas = []

    def obter(url, *, params, **kw):
        chamadas.append([params["limite"], params["pagina"]])
        return page(params, total=total)

    pet.session.get.side_effect = obter
    parcial = pet.run("primeiro")
    assert parcial["estado"] == "parcial" and len(chamadas) == 24
    registrado, controle = db.execute(
        "SELECT progresso,controle_pet FROM janelas"
    ).fetchone()
    fila = registrado["fila"]
    assert fila and fila[0][0] == 8 and registrado["revalidar"]
    assert parcial["dias"][dia]["prova_posicoes"] == controle["prova_posicoes"]
    assert pet.run("primeiro") == parcial
    completo = pet.run("segundo")
    assert chamadas[24:] == [[1, 1], *fila, [1, 1]]
    assert completo["estado"] == "concluida"
    assert completo["dias"][dia]["lidos"] == total
    assert db.execute("SELECT count(*) FROM pedidos").fetchone() == (total,)


def test_diagnostico_na_fila_instalada_sem_alterar_as_tabelas(pet, legado):
    from operacao.pets.migrar_repasses import diagnosticar

    db = pet.observer
    instalar_formato_observado(db, legado, consumido=True)
    db.execute("ALTER TABLE janelas DROP COLUMN controle_pet")
    antes = estado(db)
    resultado = diagnosticar(db)
    assert resultado["janelas_abertas"] == 8
    assert resultado["com_geracao_comprovada"] == 7
    assert resultado["sem_identidade"] == 1
    assert resultado["geracao_pendente"] == 0
    assert resultado["controle_pet"] == "ausente"
    assert resultado["permissoes_executor"]
    assert not resultado["pronto_para_conferir"]
    assert estado(db) == antes
    assert "legado-" not in json.dumps(resultado)
    db.execute("ALTER TABLE janelas ADD COLUMN controle_pet jsonb")
    assert diagnosticar(db)["pronto_para_conferir"]
    db.execute("UPDATE janelas SET progresso=progresso-'geracao' WHERE NOT fechado")
    sem_provas = diagnosticar(db)
    assert sem_provas["geracao_pendente"] == 7
    assert not sem_provas["pronto_para_conferir"]


def test_migracao_rejeita_tabela_temporaria_no_lugar_do_estado_real(pet, legado):
    db = pet.observer
    antes = estado(db)
    db.execute("CREATE TEMP TABLE janelas AS TABLE janelas")
    with pytest.raises(ValueError):
        migrar(db, legado)
    db.execute("DROP TABLE pg_temp.janelas")
    assert antes == estado(db)


def test_geracao_invalidada_pelo_executor_legado_impede_migracao(pet, legado):
    from operacao.pets.migrar_repasses import diagnosticar

    db = pet.observer
    instalar_formato_observado(db, legado, consumido=True)
    db.execute("""
        UPDATE janelas
        SET progresso=jsonb_set(progresso,'{_nf_fila,geracao_invalidada}',progresso->'geracao')
        WHERE dia='2026-12-12'
    """)
    antes = estado(db)
    r = diagnosticar(db)
    assert r["geracao_pendente"] == 1
    assert not r["pronto_para_conferir"]
    with pytest.raises(ValueError, match="Geração invalidada"):
        migrar(db, legado)
    assert estado(db) == antes


def test_porte_de_geracao_recusa_executor_desconhecido():
    from operacao.pets.porte_geracao_legada import portar

    with pytest.raises(ValueError, match="diverge do inventário"):
        portar(b"# Executor de outra revisao\n")


def test_cli_diagnostica_sem_mapa_e_bloqueia_estrutura_incompativel(
    pet, legado, tmp_path, capsys
):
    db = pet.observer
    instalar_formato_observado(db, legado, consumido=True)
    dsn = tmp_path / "dsn"
    dsn.write_text("temporario")
    args = ["--diagnosticar", "--dsn-arquivo", str(dsn)]
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["pronto_para_conferir"]
    db.execute("ALTER TABLE janelas ALTER COLUMN controle_pet SET DEFAULT '{}'::jsonb")
    assert main(args) == 2
    resposta = json.loads(capsys.readouterr().out)
    assert resposta["controle_pet"] == "incompativel"
    assert not resposta["pronto_para_conferir"]
    with pytest.raises(ValueError):
        migrar(db, legado)
    with pytest.raises(SystemExit):
        main([*args, "--mapa", "invalido"])


def test_diagnostico_515_recibos_sem_presumir_envio_vazio(pet, legado):
    from operacao.pets.migrar_repasses import diagnosticar

    db = pet.observer
    instalar_formato_observado(db, legado, consumido=False)
    db.execute("""INSERT INTO recibos SELECT t,x::text,jsonb_build_object(
    'rotina',t,'segmento','PET','ambiente','homologacao','execucao',x::text,
    'leitura','2026-12-10T00:10:00-03:00','dias',jsonb_build_object('2026-12-07','{}'::jsonb))
    FROM generate_series(1,394) x CROSS JOIN LATERAL
        (SELECT CASE WHEN x<=379 THEN 'incremental' ELSE 'noturno' END t) r""")
    db.execute("""INSERT INTO recibos SELECT 'incremental',x::text,jsonb_build_object(
    'rotina','incremental','segmento','PET','ambiente','homologacao','execucao',x::text,
    'leitura','2026-12-10T00:10:00-03:00','dias','{}'::jsonb,'recebidas_do_noturno','[]'::jsonb)
    FROM generate_series(395,514) x""")
    db.execute("UPDATE janelas SET progresso=progresso-'geracao' WHERE NOT fechado")
    antes = estado(db)
    r = diagnosticar(db)
    assert r["formatos_recibos"] == dict(
        sem_lista_incremental=379, sem_lista_noturno=15, raiz=120, fila=1
    )
    assert r["janelas_sem_prova_de_repasses"] == 1 and not r["pronto_para_conferir"]
    assert r["geracao_pendente"] == 7 and r["sem_identidade"] == 1
    with pytest.raises(ValueError, match="sem lista"):
        migrar(db, legado)
    assert estado(db) == antes


@pytest.mark.parametrize("delta", [0.215568, 0.337293, 0.201148, 1.0, 1.000001])
def test_espera_curta_libera_trava_e_rele(pet, legado, clock, monkeypatch, delta):
    import executor

    db = pet.observer
    instalar_formato_observado(db, legado, consumido=False)
    migrar(db, legado, aplicar=migrar(db, legado)["sha256"])
    clock.elapsed = 90 - delta
    esperas = []

    def pausa(s):
        pet.session.get.assert_not_called()
        with executor.trava_pedidos(db, ValueError("trava retida")):
            esperas.append(s)
            clock.elapsed += s

    monkeypatch.setattr(executor, "sleep", pausa)
    pet.session.get.side_effect = lambda url, **kw: response(kw["params"], status=500)
    r = pet.run("tempo")
    assert r["selecao"]["limite_extras"] == 2
    assert r["selecao"]["instante_belem"] == r["corte"]
    assert r["selecao"]["espera_planejada_us"] == (
        round(delta * 1_000_000) if delta <= 1 else 0
    )
    if delta <= 1:
        assert esperas == [delta] and r["recebidas_do_noturno"] == [
            "legado-12",
            "legado-7",
        ]
        assert pet.run("tempo") == r and esperas == [delta]
    else:
        assert not esperas and r["retomar_em"]
        pet.session.get.assert_not_called()


def test_lote_antigo_consumido_com_ordens_distintas(pet, legado):
    db = pet.observer
    instalar_formato_observado(db, legado, consumido=True)
    inverter_recebimento(db)
    legado["conferir_ordem_legada"] = True
    antes = estado(db)
    r = migrar(db, legado)
    assert r["lotes_invertidos"] == 1 and not r["repasses"]
    migrar(db, legado, aplicar=r["sha256"])
    ordens = db.execute("""SELECT controle_pet->'ordens_legadas' FROM janelas
        WHERE controle_pet ? 'ordens_legadas' ORDER BY dia""").fetchall()
    assert ordens == [({"envio": 1, "consumo": 0},), ({"envio": 0, "consumo": 1},)]
    migrar(db, legado, reverter=r["sha256"])
    assert estado(db) == antes


def test_outro_executor_conclui_durante_espera(pet, legado, clock, monkeypatch):
    import executor

    db = pet.observer
    instalar_formato_observado(db, legado, consumido=False)
    migrar(db, legado, aplicar=migrar(db, legado)["sha256"])
    clock.elapsed = 89.5
    provas = []
    pet.session.get.side_effect = lambda url, **kw: response(kw["params"], status=500)

    def concorrente(s):
        clock.elapsed += s
        resposta = pet.run("mesmo-id")
        provas.append((resposta, pet.session.get.call_count))

    monkeypatch.setattr(executor, "sleep", concorrente)
    r = pet.run("mesmo-id")
    assert provas == [(r, pet.session.get.call_count)]
    assert len(r["recebidas_do_noturno"]) == 2


def test_recibo_lista_nula_nao_e_legado(pet, legado):
    from operacao.pets.migrar_repasses import diagnosticar

    db = pet.observer
    instalar_formato_observado(db, legado, consumido=False)
    db.execute(
        """UPDATE recibos SET resultado=jsonb_set(resultado,'{fila,encaminhadas}', 'null')"""
    )
    with pytest.raises(ValueError, match="corrompida"):
        diagnosticar(db)


def repetir_em_processo_novo(esquema):
    """Abre o executor sem a memória, a sessão ou os mocks do processo inicial."""
    import os
    from pathlib import Path
    from unittest.mock import patch

    import executor

    assert executor.AMBIENTE == "homologacao"
    assert esquema.startswith("pet_test_") and esquema.isidentifier()
    dsn = Path(os.environ["HUB_TEST_DSN_FILE"]).read_text().strip()
    with (
        psycopg.connect(dsn, autocommit=True, options=f"-c search_path={esquema},pg_catalog") as db,
        patch.object(executor, "sessao", side_effect=AssertionError("Acesso à fonte")),
        patch.object(executor, "segredo", side_effect=AssertionError("Leitura externa")),
    ):
        assert db.info.dbname == "nexoflow_hub_hml"
        assert db.execute("SELECT current_schema()").fetchone() == (esquema,)
        return [
            executor.executar_pedidos(db, "incremental", chave)
            for chave in ("retomada", "concorrente")
        ]


@pytest.mark.parametrize("invertido", [False, True])
def test_repasses_sobrevivem_a_concorrencia_reabertura_e_repeticao(
    pet, legado, clock, monkeypatch, invertido
):
    """Duas execuções distintas disputam o mesmo lote durante a espera curta."""
    import executor

    db = pet.observer
    instalar_formato_observado(db, legado, consumido=invertido)
    if invertido:
        inverter_recebimento(db)
        legado["conferir_ordem_legada"] = True
    inicial = estado(db)
    plano = migrar(db, legado)
    assert estado(db) == inicial
    chave = plano["sha256"]
    migrar(db, legado, aplicar=chave)
    migrar(db, legado, reverter=chave)
    assert estado(db) == inicial
    migrar(db, legado, aplicar=chave)
    clock.elapsed = 89.5
    pet.session.get.side_effect = lambda url, **kw: response(kw["params"], status=500)
    lote = []

    def disputar(s):
        assert s == 0.5 and not lote
        clock.elapsed += s
        lote.append(pet.run("concorrente"))

    monkeypatch.setattr(executor, "sleep", disputar)
    segundo = pet.run("retomada")
    assert len(lote) == 1
    primeiro = lote[0]
    assert primeiro["recebidas_do_noturno"] == (
        [] if invertido else ["legado-12", "legado-7"]
    )
    assert not segundo["recebidas_do_noturno"]
    # O executor abre uma sessão nova a cada chamada. O recibo persistido
    # deve bastar para as duas reentregas, inclusive depois de novo progresso.
    clock.elapsed += 3600
    assert not pet.run("seguinte")["recebidas_do_noturno"]
    chamadas = pet.session.get.call_count
    from multiprocessing import get_context

    depois, versoes = estado(db), controles(db)
    esquema = db.execute("SELECT current_schema()").fetchone()[0]
    with get_context("spawn").Pool(1) as pool:
        leitura = pool.apply_async(repetir_em_processo_novo, (esquema,))
        assert leitura.get(timeout=30) == [segundo, primeiro]
    assert (estado(db), controles(db)) == (depois, versoes)
    assert pet.run("retomada") == segundo
    assert pet.run("concorrente") == primeiro
    assert pet.session.get.call_count == chamadas
    with pytest.raises(ValueError):
        migrar(db, legado, reverter=chave)
    assert estado(db) == depois
