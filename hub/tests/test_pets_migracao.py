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
        dias={d: dict(id=j["id"], fechado=False) for d, j in janelas.items()},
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
    assert (plano["janelas"], plano["repasses"], plano["posicoes"]) == (4, 2, 3)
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
    db.execute("DELETE FROM recibos")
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
    assert (plano["janelas"], plano["repasses"], plano["posicoes"]) == (8, 2, 3)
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
