"""Cópia PET sintética, restrita a tabelas temporárias e sem dados da FARMA."""

import os
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg
import pytest
from operacao.pets.cac import (
    FontesPet,
    consultar,
    dentro_da_janela,
    restricao_sql,
    validar_origem,
)
from psycopg import sql
from psycopg.rows import dict_row

CONTA = ZoneInfo("America/Bogota")
INICIO = datetime(2026, 10, 1, tzinfo=CONTA)
FIM = datetime(2026, 11, 1, tzinfo=CONTA)
CLIQUE = FIM - timedelta(seconds=2)
ABERTURA = CLIQUE + timedelta(seconds=4)
LIMITE = CLIQUE + timedelta(hours=168)
DDL = restricao_sql(
    "pg_temp", clique="toque", abertura="inicio_chat", emissao="emitido"
)
FONTES = FontesPet(
    recibo=sql.SQL("SELECT * FROM pg_temp.recibos_pet"),
    midia=sql.SQL("SELECT * FROM pg_temp.midia_pet"),
    pedidos=sql.SQL("""
        SELECT a.segmento, a.revisao, a.geracao, a.anuncio, a.pedido, a.comprador,
               a.toque AS clique, a.inicio_chat AS abertura, a.emitido AS emissao,
               a.receita_centavos, o.valido AND o.valor = a.receita_centavos
                 AND o.emissao = a.emitido AND o.comprador = a.titular AS confirmado
        FROM pg_temp.meta_atribuicoes a LEFT JOIN pg_temp.pedidos_pet o
          USING (segmento, revisao, geracao, pedido)
    """),
)


@pytest.fixture(scope="module")
def base_pet():
    arquivo = Path(os.environ["HUB_TEST_DSN_FILE"])
    with psycopg.connect(arquivo.read_text().strip()) as conn:
        assert conn.info.dbname == "nexoflow_hub_hml"
        conn.execute("""
            SET LOCAL TIME ZONE 'America/Belem';
            CREATE TEMP TABLE recibos_pet (
                segmento text, revisao text, geracao text, inicio timestamptz, fim timestamptz,
                coletado_em timestamptz, completa boolean, qtd_anuncios int, qtd_pedidos int
            );
            CREATE TEMP TABLE midia_pet (
                segmento text, revisao text, geracao text, inicio timestamptz, fim timestamptz,
                campanha text, conjunto text, anuncio text, investimento_centavos bigint
            );
            CREATE TEMP TABLE meta_atribuicoes (
                segmento text, revisao text, geracao text, pedido text, anuncio text, titular text,
                comprador text, receita_centavos bigint, toque timestamptz,
                inicio_chat timestamptz, emitido timestamptz,
                CHECK (emitido BETWEEN inicio_chat AND inicio_chat + interval '168 hours')
            );
            CREATE TEMP TABLE pedidos_pet (
                segmento text, revisao text, geracao text, pedido text, comprador text,
                emissao timestamptz, valor bigint, valido boolean
            )
        """)
        conn.execute(
            """INSERT INTO recibos_pet VALUES ('PET','r','g',%s,%s,%s,true,2,2)""",
            (INICIO, FIM, FIM + timedelta(hours=168)),
        )
        for pedido, anuncio, valor in (("p1", "101", 12000), ("p2", "102", 19220)):
            conn.execute(
                """INSERT INTO midia_pet VALUES ('PET','r','g',%s,%s,'10','20',%s,21693)""",
                (INICIO, FIM, anuncio),
            )
            conn.execute(
                """INSERT INTO meta_atribuicoes VALUES
                    ('PET','r','g',%s,%s,'titular','chave-privada',%s,%s,%s,%s)""",
                (pedido, anuncio, valor, CLIQUE, ABERTURA, LIMITE),
            )
        conn.execute("""
            INSERT INTO pedidos_pet SELECT segmento, revisao, geracao, pedido, titular,
                   emitido, receita_centavos, true FROM meta_atribuicoes
        """)
        yield conn
        conn.rollback()


@pytest.fixture
def db(base_pet):
    with base_pet.transaction(force_rollback=True):
        yield base_pet


def ler(db, nivel=None, codigo=None, inicio=INICIO, fim=FIM):
    return consultar(
        db,
        FONTES,
        revisao="r",
        geracao="g",
        inicio=inicio,
        fim=fim,
        nivel=nivel,
        codigo=codigo,
    )


def test_regressao_do_segundo_excedente_nas_tres_buscas_e_no_cartao(db):
    # A restrição pelo início da conversa permite o erro reproduzido no reteste.
    db.execute("UPDATE meta_atribuicoes SET emitido = emitido + interval '1 second'")
    db.execute("UPDATE pedidos_pet SET emissao = emissao + interval '1 second'")
    assert db.execute("SELECT count(*) FROM meta_atribuicoes").fetchone() == (2,)
    db.execute(DDL)
    validar = "ALTER TABLE meta_atribuicoes VALIDATE CONSTRAINT pet_clique_168h"
    with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
        db.execute(validar)
    for filtro in ((), ("campanha", "10"), ("conjunto", "20"), ("anuncio", "101")):
        r = ler(db, *filtro)
        assert r["pedidos"] is r["cac"] is r["receita_centavos"] is r["roas"] is None
        assert not r["completa"] and not r["compras"] and r["investimento_centavos"]
    # O DDL preservou as duas linhas antigas. As novas escritas já são protegidas.
    with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
        db.execute("INSERT INTO meta_atribuicoes SELECT * FROM meta_atribuicoes")
    db.execute("UPDATE meta_atribuicoes SET emitido = %s", (LIMITE,))
    db.execute(validar)


@pytest.mark.parametrize(
    "abertura,emissao,aceita",
    [
        (CLIQUE, CLIQUE, True),
        (ABERTURA, ABERTURA - timedelta(seconds=1), False),
        (ABERTURA, ABERTURA, True),
        (ABERTURA, LIMITE, True),
        (ABERTURA, LIMITE + timedelta(microseconds=1), False),
        (ABERTURA, LIMITE + timedelta(seconds=1), False),
        (ABERTURA, CLIQUE + timedelta(days=8), False),
        (CLIQUE - timedelta(seconds=1), ABERTURA, False),
        (None, LIMITE, False),
        (ABERTURA, None, False),
    ],
)
def test_produtor_restricao_e_leitor_usam_os_mesmos_limites(
    db, abertura, emissao, aceita
):
    assert dentro_da_janela(CLIQUE, abertura, emissao) is aceita
    db.execute(DDL)
    gravar = "UPDATE meta_atribuicoes SET inicio_chat = %s, emitido = %s"
    if not aceita:
        with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
            db.execute(gravar, (abertura, emissao))
        return
    db.execute(gravar, (abertura, emissao))
    db.execute("UPDATE pedidos_pet SET emissao = %s", (emissao,))
    assert ler(db)["pedidos"] == 2


def test_produtor_conta_horas_reais_e_exige_fuso():
    # O relógio civil volta uma hora durante a semana em Nova York.
    clique = datetime(2026, 10, 31, 12, tzinfo=ZoneInfo("America/New_York"))
    fim = clique + timedelta(days=7)
    assert not dentro_da_janela(clique, clique, fim)
    assert dentro_da_janela(clique, clique, fim - timedelta(hours=1))
    assert not dentro_da_janela(clique.replace(tzinfo=None), clique, fim)


def test_cac_deduplica_no_periodo_do_clique_e_detalhe_nao_expoe_chaves(db):
    db.execute("INSERT INTO meta_atribuicoes SELECT * FROM meta_atribuicoes")
    db.execute("INSERT INTO midia_pet SELECT * FROM midia_pet")
    for filtro in ((), ("campanha", "10"), ("conjunto", "20")):
        r = ler(db, *filtro)
        assert r["completa"] and r["revisao"] == "r" and r["geracao"] == "g"
        assert r["pedidos"] == len(r["compras"]) == 2
        assert r["compradores"] == 1 and r["receita_centavos"] == 31220
        assert r["cac"] == Decimal("433.86") and r["cpa"] == Decimal("216.93")
        assert r["roas"] == Decimal("0.72")
        assert "chave-privada" not in str(r) and "p1" not in str(r)
    assert ler(db, "grupo", "20") == ler(db, "conjunto", "20")
    ad = ler(db, "anuncio", "101")
    assert ad["pedidos"] == 1 and ad["receita_centavos"] == 12000
    db.execute("UPDATE meta_atribuicoes SET comprador = 'outro' WHERE pedido = 'p2'")
    assert ler(db)["cac"] == Decimal("216.93")
    fim = datetime(2026, 12, 1, tzinfo=CONTA)
    db.execute(
        "UPDATE recibos_pet SET inicio=%s, fim=%s, coletado_em=%s, qtd_pedidos=0",
        (FIM, fim, fim + timedelta(hours=168)),
    )
    db.execute("UPDATE midia_pet SET inicio=%s, fim=%s", (FIM, fim))
    r = ler(db, inicio=FIM, fim=fim)
    assert r["completa"] and r["pedidos"] == 0 and r["cac"] is None


def test_comprador_ausente_preserva_pedidos_valor_e_cpa(db):
    db.execute("UPDATE meta_atribuicoes SET comprador=NULL WHERE pedido='p1'")
    r = ler(db)
    assert not r["completa"] and r["compradores"] is r["cac"] is None
    assert r["receita_centavos"] == 31220 and r["cpa"] == Decimal("216.93")
    assert r["pedidos"] == 2 and len(r["compras"]) == 2


@pytest.mark.parametrize(
    "inconsistencia",
    [
        "UPDATE pedidos_pet SET comprador='divergente' WHERE pedido='p1'",
        "UPDATE pedidos_pet SET valor=123 WHERE pedido='p1'",
        "UPDATE pedidos_pet SET valido=false WHERE pedido='p1'",
        "UPDATE meta_atribuicoes SET geracao='g2' WHERE pedido='p1'",
        "UPDATE meta_atribuicoes SET anuncio='' WHERE pedido='p1'",
        "UPDATE midia_pet SET anuncio='inválido' WHERE anuncio='101'",
        "UPDATE midia_pet SET anuncio='' WHERE anuncio='101'",
        """INSERT INTO meta_atribuicoes SELECT segmento,revisao,geracao,pedido,
            '102',titular,comprador,receita_centavos,toque-interval '40 days',inicio_chat,emitido
            FROM meta_atribuicoes WHERE pedido='p1'""",
    ],
)
def test_vinculo_divergente_nao_apaga_midia_ou_outro_pedido(db, inconsistencia):
    db.execute(inconsistencia)
    for filtro in ((), ("campanha", "10"), ("conjunto", "20")):
        r = ler(db, *filtro)
        assert not r["completa"] and r["pedidos"] == 1
        assert r["receita_centavos"] == 19220 and r["investimento_centavos"] == 43386


def test_falta_de_evidencia_nao_equivale_a_zero(db):
    db.execute("UPDATE recibos_pet SET qtd_pedidos=NULL")
    assert not ler(db)["completa"]
    db.execute("DELETE FROM meta_atribuicoes")
    assert ler(db)["pedidos"] is None
    db.execute("UPDATE recibos_pet SET qtd_pedidos=0")
    assert ler(db)["pedidos"] == 0


def test_coleta_antes_de_encerrar_a_janela_ou_antes_das_compras(db):
    db.execute("UPDATE recibos_pet SET coletado_em=%s", (LIMITE,))
    assert not ler(db)["completa"] and ler(db)["pedidos"] == 2
    db.execute("UPDATE recibos_pet SET coletado_em=%s", (ABERTURA,))
    assert ler(db)["pedidos"] is None


@pytest.mark.parametrize(
    "troca",
    [
        "UPDATE recibos_pet SET revisao='r2'",
        "UPDATE recibos_pet SET geracao='g2'",
        "UPDATE recibos_pet SET segmento='FARMA'",
        "INSERT INTO recibos_pet SELECT * FROM recibos_pet",
    ],
)
def test_cartao_e_busca_recusam_troca_de_revisao_ou_ambiguidade(db, troca):
    assert ler(db)["completa"]
    db.execute(troca)
    for filtro in ((), ("anuncio", "101")):
        with pytest.raises(ValueError, match="Revisão PET"):
            ler(db, *filtro)


@pytest.mark.parametrize(
    "reentrega",
    [
        """INSERT INTO midia_pet SELECT segmento,revisao,'g2',inicio,fim,campanha,
               conjunto,anuncio,investimento_centavos FROM midia_pet WHERE anuncio='101'""",
        """INSERT INTO meta_atribuicoes SELECT segmento,revisao,'g2',pedido,anuncio,
               titular,comprador,receita_centavos,toque,inicio_chat,emitido
               FROM meta_atribuicoes WHERE pedido='p1'""",
    ],
)
def test_geracao_paralela_na_mesma_revisao_nunca_recebe_cobertura_integral(
    db, reentrega
):
    db.execute(reentrega)
    r = ler(db)
    assert not r["completa"] and r["pedidos"] == 2
    assert r["receita_centavos"] == 31220 and r["investimento_centavos"] == 43386


def test_sem_saldo_apurado_com_linha_invalida_nao_confirma_zero(db):
    db.execute("UPDATE recibos_pet SET qtd_pedidos=0")
    db.execute("UPDATE pedidos_pet SET valido=false")
    r = ler(db)
    assert not r["completa"] and r["pedidos"] is None


def test_compras_limitadas_preservam_totais_da_pesquisa(db):
    db.execute("""
        INSERT INTO meta_atribuicoes SELECT segmento, revisao, geracao, 'extra-'||i,
             anuncio, titular, comprador, 100, toque, inicio_chat, emitido
        FROM meta_atribuicoes CROSS JOIN generate_series(1,99) i WHERE pedido='p1';
        INSERT INTO pedidos_pet SELECT segmento, revisao, geracao, pedido, titular,
             emitido, receita_centavos, true FROM meta_atribuicoes WHERE pedido LIKE 'extra-%';
        UPDATE recibos_pet SET qtd_pedidos=101;
    """)
    r = ler(db, "conjunto", "20")
    assert r["truncado"] and len(r["compras"]) == 100
    assert r["pedidos"] == 101 and r["receita_centavos"] == 41120


def test_anuncio_so_com_zeros_em_ambas_as_fontes_nao_atribui_venda(db):
    db.execute("""
        UPDATE midia_pet SET anuncio='000' WHERE anuncio='101';
        UPDATE meta_atribuicoes SET anuncio='000' WHERE anuncio='101'
    """)
    for filtro in ((), ("campanha", "10"), ("conjunto", "20"), ("anuncio", "102")):
        r = ler(db, *filtro)
        assert not r["completa"] and r["dimensoes_pendentes"] == ["anuncio"]
        assert r["pedidos"] == 1 and r["receita_centavos"] == 19220
        assert [c["anuncio"] for c in r["compras"]] == ["102"]
        assert r["investimento_centavos"] == (
            21693 if filtro == ("anuncio", "102") else 43386
        )


@pytest.mark.parametrize("nivel", ["campanha", "conjunto", "grupo", "anuncio"])
@pytest.mark.parametrize("codigo", ["0", "000", "0" * 25, " 101", "１２３", "1" * 26])
def test_pesquisa_recusa_identificacao_invalida_antes_da_leitura(nivel, codigo):
    with pytest.raises(ValueError, match="Filtro"):
        ler(None, nivel, codigo)


@pytest.mark.parametrize("nivel,codigo", [("campanha", "10"), ("conjunto", "20")])
@pytest.mark.parametrize("falha", [None, "", "000", "1a", "1 "])
def test_dimensao_sem_identificacao_sinaliza_todos_os_filtros(db, nivel, codigo, falha):
    db.execute(
        sql.SQL("UPDATE midia_pet SET {}=%s WHERE anuncio='101'").format(
            sql.Identifier(nivel)
        ),
        (falha,),
    )
    # O anúncio oficial ainda comprova a compra. A relação ausente não autoriza
    # atribuir a venda à campanha ou ao conjunto pesquisado.
    for filtro in ((), ("campanha", "10"), ("conjunto", "20"), ("anuncio", "101")):
        r = ler(db, *filtro)
        assert not r["completa"] and r["dimensoes_pendentes"] == [nivel]
        if filtro == (nivel, codigo):
            assert r["pedidos"] == 1 and r["receita_centavos"] == 19220
        elif not filtro:
            assert r["pedidos"] == 2 and r["receita_centavos"] == 31220
            assert r["investimento_centavos"] == 43386


@pytest.mark.parametrize("marca", [" ", "\t", "\n", "\u00a0", "\u200b"])
def test_chave_fora_da_forma_canonica_preserva_compras_sem_calcular_cac(db, marca):
    db.execute(
        "UPDATE meta_atribuicoes SET comprador=comprador||%s WHERE pedido='p1'",
        (marca,),
    )
    for filtro in ((), ("campanha", "10"), ("conjunto", "20"), ("anuncio", "101")):
        r = ler(db, *filtro)
        assert not r["completa"] and r["compradores"] is r["cac"] is None
        assert r["cpa"] == Decimal("216.93") and "chave-privada" not in str(r)
        if not filtro:
            assert r["pedidos"] == 2 and r["receita_centavos"] == 31220


def test_chaves_opacas_distintas_permanecem_distintas(db):
    db.execute(
        "UPDATE meta_atribuicoes SET comprador=upper(comprador) WHERE pedido='p1'"
    )
    r = ler(db)
    assert r["completa"] and r["compradores"] == 2 and r["cac"] == Decimal("216.93")


def test_identificador_invalido_repetido_preserva_gastos_distintos(db):
    db.execute("""
        UPDATE midia_pet SET campanha='11' WHERE anuncio='102';
        UPDATE midia_pet SET anuncio='000';
    """)
    r = ler(db)
    assert not r["completa"] and r["dimensoes_pendentes"] == ["anuncio"]
    assert r["pedidos"] is None and r["investimento_centavos"] == 43386


@pytest.mark.parametrize(
    "origem,campo,valor",
    [
        ("recibo", "geracao", None),
        ("recibo", "revisao", "outra"),
        ("recibo", "coletado_em", LIMITE - timedelta(seconds=1)),
        ("midia", "segmento", "FARMA"),
        ("midia", "conjunto", "000"),
        ("midia", "campanha", None),
        ("midia", "inicio", FIM),
        ("pedido", "geracao", "outra"),
        ("pedido", "pedido", ""),
        ("pedido", "receita_centavos", -1),
        ("pedido", "confirmado", False),
        ("pedido", "anuncio", "999"),
        ("pedido", "emissao", LIMITE + timedelta(seconds=1)),
    ],
)
def test_guarda_do_produtor_valida_recibo_dimensoes_e_janela(db, origem, campo, valor):
    with db.cursor(row_factory=dict_row) as cur:
        dados = dict(
            recibo=cur.execute(FONTES.recibo).fetchone(),
            midia=cur.execute(
                FONTES.midia + sql.SQL(" WHERE anuncio='101'")
            ).fetchone(),
            pedido=cur.execute(
                FONTES.pedidos + sql.SQL(" WHERE anuncio='101'")
            ).fetchone(),
        )
    validar_origem(**dados)
    dados[origem][campo] = valor
    with pytest.raises(ValueError, match="PET"):
        validar_origem(**dados)


def test_guarda_exige_recibo():
    with pytest.raises(ValueError, match="PET"):
        validar_origem(
            recibo=None, midia={"segmento": "PET"}, pedido={"segmento": "PET"}
        )


@pytest.mark.parametrize(
    "primeiro,segundo", [(None, None), ("000", "000"), ("0", None), (" ", "00")]
)
def test_verba_sem_identidade_nao_vira_custo_estimado(db, primeiro, segundo):
    db.execute("DELETE FROM meta_atribuicoes WHERE pedido='p2'")
    db.execute("UPDATE recibos_pet SET qtd_anuncios=3,qtd_pedidos=1")
    db.execute("UPDATE midia_pet SET investimento_centavos=11693 WHERE anuncio='101'")
    db.execute(
        "UPDATE midia_pet SET anuncio=%s,investimento_centavos=5000 WHERE anuncio='102'",
        (primeiro,),
    )
    db.execute(
        """INSERT INTO midia_pet SELECT segmento,revisao,geracao,inicio,fim,
               campanha,conjunto,%s,5000 FROM midia_pet WHERE anuncio='101'""",
        (segundo,),
    )
    for filtro in ((), ("campanha", "10"), ("grupo", "20")):
        r = ler(db, *filtro)
        assert not r["completa"] and r["investimento_ambiguo"]
        assert r["subtotal_identificado_centavos"] == 11693
        assert r["investimento_centavos"] is r["cac"] is r["cpa"] is r["roas"] is None
        assert r["pedidos"] == 1 and r["receita_centavos"] == 12000
    individual = ler(db, "anuncio", "101")
    assert not individual["investimento_ambiguo"] and individual["cac"] == Decimal(
        "116.93"
    )
    db.execute("DELETE FROM midia_pet WHERE anuncio IS DISTINCT FROM '101'")
    db.execute("UPDATE recibos_pet SET qtd_anuncios=1")
    db.execute("INSERT INTO midia_pet SELECT * FROM midia_pet")
    assert ler(db)["completa"] and ler(db)["investimento_centavos"] == 11693
