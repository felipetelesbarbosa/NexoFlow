"""Vendas FARMA depende de uma revisão READY e de valores exatos."""

from contextlib import contextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

import pytest
from nexoflow_hub import metricas

REVISION = UUID("e28b3606-c8b1-4840-86d2-08c16d6fab89")
DAY = date(2026, 11, 1)


@pytest.fixture
def source(monkeypatch):
    data = {
        "ready": {"revisao": REVISION, "versao": 14},
        "rows": [],
        "now": datetime(2026, 12, 14, 2, 59, 59, tzinfo=UTC),
        "v2": True,
        "statements": [],
        "papel": metricas.ROLE,
    }

    class DB:
        @contextmanager
        def cursor(self, **_kwargs):
            yield self

        def execute(self, sql, params=None):
            data["statements"].append((sql.strip(), params))
            return self

        def fetchone(self):
            sql, params = data["statements"][-1]
            if "SELECT 1 FROM farma.ds_bi_itens" in sql:
                return next((row for row in data["items"] if params[0] <= row["data"] <= params[1]), None)
            if "has_function_privilege" in data["statements"][-1][0]:
                return {"presente": data["v2"] and "_v2(" in data["statements"][-1][1][0]}
            if "current_database" in data["statements"][-1][0]:
                return {"banco": metricas.DATABASE, "papel": data["papel"]}
            return data["ready"]

        def fetchall(self):
            sql, params = data["statements"][-1]
            if "NULL AS compradores" in sql:
                return [dict(row, pedidos=None, receita=None, primeiros=None, compradores=None, parciais=None)
                        for row in data["rows"]]
            if "ds_atribuicao_periodo_v2" in sql and not params[2]:
                return data.get("ads", data["rows"])
            return data["rows"]

    @contextmanager
    def connect(*_args, **_kwargs):
        yield DB()

    class Clock:
        @staticmethod
        def now(tz):
            return data["now"].astimezone(tz)

    monkeypatch.setattr(metricas, "datetime", Clock)
    monkeypatch.setattr(metricas.psycopg, "connect", connect)
    return data


def test_sales_cutoff_uses_belem_midnight_and_preserves_uncovered_days(source):
    start, end = date(2026, 12, 13), date(2026, 12, 14)
    source["rows"] = [
        {
            "data": start,
            "pedidos": Decimal(1),
            "faturamento_produtos": Decimal(100),
            "faturamento_frete": Decimal(5),
            "faturamento_total": Decimal(105),
        },
        {
            "data": end,
            "pedidos": Decimal(0),
            "faturamento_produtos": Decimal(0),
            "faturamento_frete": Decimal(0),
            "faturamento_total": Decimal(0),
        },
    ]
    report = metricas.read_sales("", start, end)
    assert report.totais.faturamento_centavos == 10500
    assert report.cobertura.dias[-1].situacao == "sem_cobertura"

    tomorrow = source["rows"][1]
    tomorrow["pedidos"] = Decimal(1)
    # Um pedido gratuito também conta como movimento.
    with pytest.raises(metricas.FutureSales):
        metricas.read_sales("", start, end)
    tomorrow["faturamento_produtos"] = tomorrow["faturamento_total"] = Decimal("123.15")
    with pytest.raises(metricas.FutureSales):
        metricas.read_sales("", start, end)
    source["now"] = datetime(2026, 12, 14, 3, tzinfo=UTC)
    assert metricas.read_sales("", start, end).totais.faturamento_centavos == 22815
    tomorrow["data"] = "2026-02-30"
    with pytest.raises(metricas.SourceUnavailable):
        metricas.read_sales("", start, end)


def test_ready_sales_and_empty_period(source):
    empty = metricas.read_sales("", DAY, DAY, REVISION)
    assert empty.totais.model_dump() == {
        "pedidos": 0,
        "produtos_centavos": 0,
        "frete_centavos": 0,
        "faturamento_centavos": 0,
    }
    assert empty.dias == []
    assert empty.revisao == REVISION
    assert (
        source["statements"][0][0]
        == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
    )
    assert source["statements"][-1][1] == (DAY, DAY, 367)
    source["rows"].append(
        {
            "data": DAY,
            "pedidos": Decimal("2"),
            "faturamento_produtos": Decimal("996.42"),
            "faturamento_frete": Decimal("12.30"),
            "faturamento_total": Decimal("1008.72"),
        }
    )
    match = metricas.read_sales("", DAY, DAY)
    assert match.totais.faturamento_centavos == 100872
    assert match.dias[0].produtos_centavos == 99642


@pytest.mark.parametrize("price", [Decimal("123.15"), Decimal(0), None])
def test_products_check_all_items_before_ranking_at_belem_midnight(source, price):
    start, end = date(2026, 12, 13), date(2026, 12, 14)
    source["now"] = datetime(2026, 12, 14, 2, 59, 59, 999000, tzinfo=UTC)
    source["items"] = [{"data": start, "receita_item": Decimal(100)}]
    metricas.read_products("", start, end, REVISION)
    assert source["statements"][-2][1] == (end, end)
    assert source["statements"][-1][1] == (start, end, 50)
    source["items"].append({"data": end, "receita_item": price})
    with pytest.raises(metricas.RevisionChanged):
        metricas.read_products("", start, end, UUID(int=0))
    with pytest.raises(metricas.FutureSales):
        metricas.read_products("", start, end, REVISION)
    assert "SELECT 1 FROM farma.ds_bi_itens" in source["statements"][-1][0]
    # A emissão passa a ser válida exatamente à meia-noite em Belém.
    source["now"] = datetime(2026, 12, 14, 3, tzinfo=UTC)
    metricas.read_products("", start, end, REVISION)
    assert "ds_metricas_publicacao" in source["statements"][-2][0]
    assert source["statements"][-1][1] == (start, end, 50)


def test_products_keep_source_totals_separate_from_limited_ranking(source):
    source["rows"] = [{
        "codigo": "510", "nome": "Produto teste", "unidades": Decimal("2.500"),
        "receita": Decimal("10.20"), "produtos_com_codigo": 54, "itens_sem_codigo": 7,
        "itens_incompletos": 1, "total_unidades": Decimal("91.500"), "total_receita": Decimal("146.20"),
    }]
    report = metricas.read_products("", DAY, DAY, REVISION)
    assert report.ranking[0].receita_centavos == 1020
    assert report.ranking[0].unidades == Decimal("2.5")
    assert report.unidades == Decimal("91.5")
    assert report.receita_centavos == 14620
    assert report.produtos_com_codigo == 54
    assert report.itens_sem_codigo == 7
    assert report.itens_incompletos == 1
    assert source["statements"][-1][1] == (DAY, DAY, 50)


def test_ads_calculates_ratios_on_brl_facts_and_preserves_unknown(source):
    row = {
        "conta_id": "123", "moeda": "BRL", "fuso": "America/Belem",
        "politica_atribuicao": "teste", "anuncio_id": "456", "campanha_nome": "Campanha teste",
        "investimento_comprovado": Decimal("251.02"), "conversas": Decimal("70"),
        "dias_parciais": 0, "fatos_sem_metrica_meta": 1, "pedidos": Decimal(3), "receita": Decimal("461.20"),
        "primeiros": Decimal(1), "compradores": Decimal(2), "parciais": 1,
    }
    source["rows"] = [row]
    report = metricas.read_ads("", DAY, DAY, REVISION)
    total = report.totais[0]
    assert (total.cpa_centavos, total.roas, total.cac_centavos) == (8367, Decimal("1.84"), 12551)
    assert total.primeiras_compras == 1 and total.compradores == 2
    assert total.conversas == Decimal("70") and total.conversas_parciais
    assert total.cobertura_parcial
    assert report.anuncios[0].anuncio == "456"

    source["rows"] = [dict(row, pedidos=None, receita=None, primeiros=None, compradores=None, parciais=None)]
    pending = metricas.read_ads("", DAY, DAY).totais[0]
    assert pending.cpa_centavos is pending.roas is pending.cac_centavos is None
    assert pending.cobertura_parcial
    source["rows"] = [dict(row, pedidos=Decimal(0), receita=Decimal(0), primeiros=Decimal(0), compradores=Decimal(0), parciais=0)]
    empty = metricas.read_ads("", DAY, DAY).totais[0]
    assert empty.pedidos == empty.compradores == empty.receita_centavos == 0
    assert empty.cpa_centavos is empty.cac_centavos is None
    assert empty.roas == 0 and not empty.cobertura_parcial


@pytest.mark.parametrize("buyers,expected", [(1, 43386), (2, 21693)])
@pytest.mark.parametrize("previous", [True, False])
def test_period_buyers_include_repeat_customers_and_are_not_summed_by_ad(source, buyers, expected, previous):
    row = {
        "conta_id": "123", "moeda": "BRL", "fuso": "America/Belem",
        "politica_atribuicao": "teste", "anuncio_id": None, "campanha_nome": None,
        "investimento_comprovado": Decimal("433.86"), "investimento_original": Decimal("999"),
        "conversas": Decimal(70), "dias_parciais": 0, "fatos_sem_metrica_meta": 0, "pedidos": Decimal(2),
        "receita": Decimal("312.20"), "compradores": Decimal(buyers),
        "primeiros": Decimal(0 if previous else buyers), "parciais": 0,
    }
    source["rows"] = [row]
    source["ads"] = [
        dict(row, anuncio_id=ad, investimento_comprovado=Decimal("216.93"),
             pedidos=Decimal(1), receita=Decimal("156.10"), compradores=Decimal(1))
        for ad in ("123", "456")
    ]
    report = metricas.read_ads("", DAY, DAY)
    total = report.totais[0]
    assert total.compradores == buyers and total.cac_centavos == expected
    assert total.cpa_centavos == 21693 and total.roas == Decimal("0.72")
    assert total.primeiras_compras == (0 if previous else buyers)
    assert [ad.cac_centavos for ad in report.anuncios] == [21693, 21693]
    assert not total.cobertura_parcial
    row["compradores"] = None
    partial = metricas.read_ads("", DAY, DAY).totais[0]
    assert partial.cobertura_parcial and partial.cac_centavos is None and partial.cpa_centavos == 21693
    row["compradores"] = Decimal(buyers)
    row["investimento_comprovado"] = None
    partial = metricas.read_ads("", DAY, DAY).totais[0]
    assert partial.cobertura_parcial and partial.cac_centavos is partial.cpa_centavos is partial.roas is None
    row["investimento_comprovado"] = Decimal("433.86")
    source["v2"] = False
    legacy = metricas.read_ads("", DAY, DAY)
    for result in legacy.totais + legacy.anuncios:
        assert result.cobertura_parcial and result.investimento == Decimal("433.86")
        assert result.compradores is result.cac_centavos is result.pedidos is None
    assert not any("ds_atribuicao_periodo_v1" in sql for sql, _ in source["statements"])


def test_ad_order_search_preserves_partial_evidence_and_accepts_typed_identifier(source):
    source["rows"] = [
        {"anuncio": "123", "campanha": "Campanha teste", "presente": True,
         "completa": False, "clique": date(2026, 10, 31), "conversa": DAY, "emissao": DAY, "vinculo": "posterior",
         "receita": Decimal("62.10")},
        {"anuncio": "321", "campanha": "Campanha teste", "presente": False,
         "completa": False, "conversa": None, "emissao": None, "vinculo": None,
         "receita": None},
    ]
    click = date(2026, 10, 31)
    report = metricas.read_ad_orders("", click, click, "campanha", "900", REVISION)
    assert report.revisao == REVISION and report.encontrado
    assert report.cobertura == "parcial"
    assert [row.receita_centavos for row in report.pedidos] == [6210]
    assert report.pedidos[0].clique == click and report.pedidos[0].emissao == DAY
    assert "ds_metricas_pedidos_anuncios_v3" in source["statements"][-1][0]
    assert source["statements"][-1][1] == (click, click, "campanha", "900")
    source["v2"] = False
    missing = metricas.read_ad_orders("", DAY, DAY, "campanha", "900", REVISION)
    assert not missing.fonte_disponivel and missing.cobertura == "sem_evidencia" and not missing.pedidos


def test_wrong_revision_absent_ready_wrong_role_and_missing_amount(source):
    with pytest.raises(metricas.RevisionChanged):
        metricas.read_sales("", DAY, DAY, UUID(int=0))
    assert "ds_bi_vendas" not in source["statements"][-1][0]
    source["ready"] = None
    with pytest.raises(metricas.SourceUnavailable):
        metricas.read_sales("", DAY, DAY)
    source["ready"] = {"revisao": REVISION, "versao": 14}
    source["papel"] = "nf_ds_farma_publish"
    with pytest.raises(metricas.SourceUnavailable):
        metricas.read_sales("", DAY, DAY)
    source["papel"] = metricas.ROLE
    source["rows"].append(
        {
            "data": DAY,
            "pedidos": Decimal("1"),
            "faturamento_produtos": None,
            "faturamento_frete": Decimal("0"),
            "faturamento_total": Decimal("11.00"),
        }
    )
    with pytest.raises(metricas.SourceUnavailable):
        metricas.read_sales("", DAY, DAY)


def test_ads_accepts_proof_only_for_matching_uuid_period_and_totals(source, tmp_path, monkeypatch):
    from datetime import UTC, datetime

    from nexoflow_hub import source_receipts
    observed = {
        "conta_id":"123","moeda":"BRL","fuso":"America/Belem","politica_atribuicao":"teste",
        "anuncio_id":None,"campanha_nome":None,"investimento_comprovado":Decimal("12.96"),
        "conversas":Decimal(9),"dias_parciais": 0, "fatos_sem_metrica_meta":0,"pedidos":Decimal(2),
        "receita":Decimal("312.20"),"primeiros":None,"compradores":Decimal(2),"parciais":1,
    }
    source["rows"] = [observed]
    proof = dict(revisao=str(REVISION),versao=14, inicio=str(DAY),fim=str(DAY),
                 grupo=["123","BRL","America/Belem","teste"],pacotes_conciliados=True,
                 novos_clientes=1, cac="12.96",conversas="9", pedidos=2,receita="312.20",
                 investimento_brl="12.96",situacao="cobertura_incompleta")
    record = source_receipts.reserve(tmp_path,"meta","123",datetime.now(UTC))
    source_receipts.finish(tmp_path,record | dict(estado="parcial",inicio=str(DAY),fim=str(DAY),comercial=proof))
    total = metricas.read_ads("", DAY, DAY, aggregates=tmp_path).totais[0]
    assert total.cac_historico_centavos == 1296 and total.cac_centavos == 648
    # Um recibo anterior com os mesmos totais não resolve gastos sem ID.
    observed.update(dias_parciais=2, investimento_original=None)
    ambiguous = metricas.read_ads("", DAY, DAY, aggregates=tmp_path).totais[0]
    assert ambiguous.cobertura_parcial and ambiguous.investimento_ambiguo
    assert ambiguous.investimento == Decimal("12.96") and ambiguous.receita_centavos == 31220
    assert ambiguous.cac_historico_centavos is ambiguous.cpa_centavos is ambiguous.cac_centavos is ambiguous.roas is None
    observed.update(dias_parciais=0, investimento_original=Decimal("12.96"))
    proof.update(apuracao_integral=True, cpa="999", roas="999")
    source_receipts.finish(tmp_path, record | dict(estado="parcial", comercial=proof))
    total = metricas.read_ads("", DAY, DAY, aggregates=tmp_path).totais[0]
    assert total.cobertura_parcial and total.cpa_centavos == 648 and total.roas == Decimal("24.09")
    source["v2"] = False
    total = metricas.read_ads("", DAY, DAY, aggregates=tmp_path).totais[0]
    assert total.cobertura_parcial and total.cac_centavos is total.pedidos is total.roas is None
    source["v2"] = True
    proof.pop("apuracao_integral")
    def previous_cac(_db, _start, _end, totals):
        totals[0].novos_clientes_historicos = 1
        totals[0].cac_historico_centavos = 1296
        return True

    partial = dict(proof, conferencia_pedidos={"somente_ready": {"quantidade": 1}},
                   novos_clientes=None, cac=None, situacao_cac="historico_incompleto", pacotes_conciliados=False)
    with monkeypatch.context() as patch:
        patch.setattr(metricas, "_attach_historical_cac", previous_cac)
        source_receipts.finish(tmp_path, record | dict(estado="parcial", comercial=partial))
        total = metricas.read_ads("", DAY, DAY, aggregates=tmp_path).totais[0]
        assert total.cac_historico_centavos is None and total.novos_clientes_historicos is None
        assert total.pedidos == 2 and total.receita_centavos == 31220
    source_receipts.finish(tmp_path, record | dict(estado="parcial", comercial=proof))
    observed["receita"] = Decimal("311.19")
    assert metricas.read_ads("",DAY,DAY,aggregates=tmp_path).totais[0].cac_historico_centavos is None
    source["rows"] = []
    assert metricas.read_ads("",DAY,DAY,aggregates=tmp_path).situacao_midia == "cobertura_incompleta"
    source_receipts.finish(tmp_path, record | dict(estado="conferido",inicio=str(DAY),fim=str(DAY),
                           leitura_midia="concluida", dias_com_midia_na_conta=[], linhas_observadas=0,
                           comercial=dict(revisao=str(REVISION), versao=14, inicio=str(DAY), fim=str(DAY),
                                          investimento_brl="0.00", situacao="sem_veiculacao")))
    assert metricas.read_ads("",DAY,DAY,aggregates=tmp_path).situacao_midia == "sem_veiculacao"
    later = source_receipts.reserve(tmp_path, "meta", "124", datetime.now(UTC))
    source_receipts.finish(tmp_path, later | dict(estado="parcial", inicio=str(DAY),fim=str(DAY),
                            leitura_midia="concluida",dias_com_midia_na_conta=[str(DAY)],comercial=proof))
    assert metricas.read_ads("",DAY,DAY,aggregates=tmp_path).situacao_midia == "cobertura_incompleta"
    # Uma nova leitura de mídia pode encontrar atividade antes de a READY responder.
    source_receipts.finish(tmp_path, later | dict(estado="parcial", inicio=str(DAY), fim=str(DAY),
                           leitura_midia="concluida", dias_com_midia_na_conta=[str(DAY)]))
    assert metricas.read_ads("", DAY, DAY, aggregates=tmp_path).situacao_midia == "cobertura_incompleta"
    source_receipts.finish(tmp_path, later | dict(estado="parcial", inicio=str(DAY), fim=str(DAY),
                           leitura_midia="concluida", dias_com_midia_na_conta=[]))
    assert metricas.read_ads("", DAY, DAY, aggregates=tmp_path).situacao_midia == "sem_veiculacao"
    source["ready"] = {"revisao":UUID(int=7),"versao":15}
    assert metricas.read_ads("",DAY,DAY,aggregates=tmp_path).situacao_midia == "cobertura_incompleta"


def test_no_sales_coverage_for_empty_or_placeholder_rows_and_no_unbacked_freight(source):
    start, end = date(2026, 12, 5), date(2026, 12, 7)
    zero = dict(data=date(2026, 12, 6), pedidos=Decimal(0), faturamento_produtos=Decimal(0),
                faturamento_frete=Decimal(0), faturamento_total=Decimal(0))
    source["rows"] = [dict(zero, data=start, pedidos=Decimal(1), faturamento_produtos=Decimal(12),
                           faturamento_total=Decimal(12)), zero]
    report = metricas.read_sales("", start, end, REVISION)
    assert report.totais.faturamento_centavos == 1200
    assert [d.situacao for d in report.cobertura.dias] == ["parcial", "sem_cobertura", "sem_cobertura"]
    source["rows"] = [dict(zero, faturamento_frete=Decimal(5), faturamento_total=Decimal(5))]
    with pytest.raises(metricas.SourceUnavailable):
        metricas.read_sales("", start, end, REVISION)


def test_no_zero_for_different_commercial_period_or_unproven_dates(source, tmp_path):
    from datetime import UTC, datetime

    from nexoflow_hub import source_receipts

    start, end = date(2026, 12, 1), date(2026, 12, 3)
    record = source_receipts.reserve(tmp_path, "meta", "200", datetime.now(UTC))
    proof = dict(revisao=str(REVISION), versao=14, inicio=str(start), fim=str(end), investimento_brl="0.00", situacao="sem_veiculacao")
    verified = record | dict(estado="conferido", inicio=str(start), fim=str(end), leitura_midia="concluida",
                             dias_com_midia_na_conta=[], linhas_observadas=0, comercial=proof)

    for change in (dict(comercial=proof | {"fim":"2026-12-02"}), dict(comercial=proof | {"versao":13}),
                   dict(comercial=proof | {"situacao":"cobertura_incompleta"}), dict(ambiente="homologacao"),
                   dict(segmento="PET"), dict(dias_com_midia_na_conta={}), dict(estado="parcial"),
                   dict(linhas_observadas=1), dict(comercial=proof | {"investimento_brl":"100.00"}),
                   dict(dias_com_midia_na_conta=["2026-12-02"])):
        source_receipts.finish(tmp_path, verified | change)
        assert metricas.read_ads("", start, end, aggregates=tmp_path).situacao_midia == "cobertura_incompleta"
    source_receipts.finish(tmp_path, verified)
    assert metricas.read_ads("", start, end, aggregates=tmp_path).situacao_midia == "sem_veiculacao"


def test_partial_ads_do_not_make_zero_orders_or_spend(source):
    source["rows"] = [dict(conta_id="1", moeda="BRL", fuso="America/Noronha", politica_atribuicao="teste",
                           anuncio_id="4", campanha_nome="Teste", investimento_comprovado=Decimal(0),
                           conversas=None, dias_parciais=1, fatos_sem_metrica_meta=1, pedidos=Decimal(0),
                           receita=Decimal(0), compradores=Decimal(0), primeiros=None, parciais=1)]
    row = metricas.read_ads("", DAY, DAY).totais[0]
    assert row.cobertura_parcial
    assert row.investimento is row.compradores is row.pedidos is row.receita_centavos is row.roas is None
