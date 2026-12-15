"""Leitura da revisão FARMA no PostgreSQL para o NexoFlow Métricas."""

from contextlib import contextmanager
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row
from pydantic import BaseModel, computed_field

from . import source_receipts

DATABASE = "nexoflow_datastudio"
ROLE = "nf_metricas_farma_leitor"
MAX_PERIOD_DAYS = 366
MAX_SAFE_INTEGER = 2**53 - 1
PRODUCT_LIMIT = 50


class SourceUnavailable(ValueError):
    pass


class FutureSales(SourceUnavailable):
    """A visão de vendas realizadas não distingue agendamentos."""


class RevisionChanged(ValueError):
    pass


class SalesTotals(BaseModel):
    pedidos: int = 0
    produtos_centavos: int = 0
    frete_centavos: int = 0
    faturamento_centavos: int = 0


class SalesDay(SalesTotals):
    data: date


class CoverageDay(BaseModel):
    data: date
    situacao: Literal["parcial", "sem_cobertura"]


class SalesCoverage(BaseModel):
    dias: list[CoverageDay]


class SalesReport(BaseModel):
    segmento: str = "FARMA"
    fonte: str = "data_studio_producao"
    revisao: UUID
    versao: int
    inicio: date
    fim: date
    totais: SalesTotals
    dias: list[SalesDay]

    @computed_field
    @property
    def cobertura(self) -> SalesCoverage:
        # A visão registra vendas, mas não certifica o fim da leitura de um dia.
        observed = {day.data for day in self.dias if day.pedidos > 0}
        dates = (
            self.inicio + timedelta(days=i)
            for i in range((self.fim - self.inicio).days + 1)
        )
        return SalesCoverage(
            dias=[
                CoverageDay(
                    data=day,
                    situacao="parcial" if day in observed else "sem_cobertura",
                )
                for day in dates
            ]
        )


class ProductRow(BaseModel):
    codigo: str | None
    nome: str
    unidades: Decimal
    receita_centavos: int


class ProductsReport(BaseModel):
    segmento: str = "FARMA"
    fonte: str = "data_studio_producao"
    revisao: UUID
    versao: int
    inicio: date
    fim: date
    produtos_com_codigo: int = 0
    itens_sem_codigo: int = 0
    itens_incompletos: int = 0
    unidades: Decimal = Decimal(0)
    receita_centavos: int = 0
    ranking: list[ProductRow]


class AdsRow(BaseModel):
    conta: str
    moeda: str
    fuso: str
    atribuicao: str
    anuncio: str | None
    campanha: str | None
    investimento: Decimal | None
    investimento_ambiguo: bool = False
    conversas: Decimal | None
    conversas_parciais: bool
    pedidos: int | None
    receita_centavos: int | None
    primeiras_compras: int | None
    compradores: int | None
    cpa_centavos: int | None
    roas: Decimal | None
    cac_centavos: int | None
    cobertura_parcial: bool
    novos_clientes_historicos: int | None = None
    cac_historico_centavos: int | None = None


class AdsReport(BaseModel):
    segmento: str = "FARMA"
    fonte: str = "data_studio_producao"
    revisao: UUID
    versao: int
    inicio: date
    fim: date
    totais: list[AdsRow]
    anuncios: list[AdsRow]
    anuncios_limitados: bool
    cac_historico_disponivel: bool = False
    situacao_midia: Literal["com_veiculacao", "sem_veiculacao", "cobertura_incompleta"] = "cobertura_incompleta"


class AdOrder(BaseModel):
    anuncio: str
    campanha: str | None
    clique: date
    conversa: date
    emissao: date
    vinculo: Literal["direto", "posterior", "sem_vinculo_conversa"]
    receita_centavos: int


class AdOrdersReport(BaseModel):
    segmento: str = "FARMA"
    fonte: str = "data_studio_producao"
    revisao: UUID
    versao: int
    inicio: date
    fim: date
    fonte_disponivel: bool = True
    encontrado: bool
    cobertura: Literal["sem_evidencia", "parcial", "completa"]
    limitado: bool
    pedidos: list[AdOrder]


def validate_source(dsn: str) -> None:
    try:
        info = conninfo_to_dict(dsn)
    except psycopg.ProgrammingError:
        raise ValueError("DSN_METRICAS_INVALIDO") from None
    if info.get("dbname") != DATABASE or info.get("user") != ROLE:
        raise ValueError("DESTINO_METRICAS_FARMA_INVALIDO")


def integer(value: Decimal | None, scale: int = 1) -> int:
    if value is None or not value.is_finite():
        raise SourceUnavailable
    scaled = value * scale
    if abs(scaled) > MAX_SAFE_INTEGER or scaled != scaled.to_integral_value():
        raise SourceUnavailable
    return int(scaled)


@contextmanager
def published_snapshot(dsn: str, expected: UUID | None):
    with (
        psycopg.connect(dsn, connect_timeout=4) as connection,
        connection.cursor(row_factory=dict_row) as db,
    ):
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        db.execute("SET LOCAL statement_timeout = '45s'")
        db.execute("SET LOCAL lock_timeout = '1500ms'")
        db.execute("SET LOCAL enable_nestloop = off")
        database = db.execute(
            "SELECT current_database() AS banco, current_user AS papel"
        ).fetchone()
        if database != {"banco": DATABASE, "papel": ROLE}:
            raise SourceUnavailable
        revision = db.execute(
            "SELECT revisao, versao FROM farma.ds_metricas_publicacao"
        ).fetchone()
        if not revision:
            raise SourceUnavailable
        if expected is not None and revision["revisao"] != expected:
            raise RevisionChanged
        yield db, revision


def sales_cutoff(start: date, end: date) -> date:
    if not 0 <= (end - start).days < MAX_PERIOD_DAYS:
        raise SourceUnavailable
    return datetime.now(ZoneInfo("America/Belem")).date()


def read_sales(
    dsn: str, start: date, end: date, expected: UUID | None = None
) -> SalesReport:
    today = sales_cutoff(start, end)
    with published_snapshot(dsn, expected) as (db, revision):
        rows = db.execute(
            """SELECT data, pedidos, faturamento_produtos, faturamento_frete, faturamento_total
               FROM farma.ds_bi_vendas WHERE data BETWEEN %s AND %s ORDER BY data
               LIMIT %s""",
            (start, end, MAX_PERIOD_DAYS + 1),
        ).fetchall()

    if len(rows) > MAX_PERIOD_DAYS:
        raise SourceUnavailable
    days: list[SalesDay] = []
    for row in rows:
        if type(row["data"]) is not date:
            raise SourceUnavailable
        day = SalesDay(
            data=row["data"],
            pedidos=integer(row["pedidos"]),
            produtos_centavos=integer(row["faturamento_produtos"], 100),
            frete_centavos=integer(row["faturamento_frete"], 100),
            faturamento_centavos=integer(row["faturamento_total"], 100),
        )
        if (
            day.pedidos < 0
            or day.produtos_centavos < 0
            or day.frete_centavos < 0
            or (day.pedidos == 0 and day.faturamento_centavos != 0)
            or day.produtos_centavos + day.frete_centavos != day.faturamento_centavos
            or not start <= day.data <= end
            or (days and days[-1].data >= day.data)
        ):
            raise SourceUnavailable
        if day.data > today and day.pedidos:
            raise FutureSales
        days.append(day)
    totals = SalesTotals(
        pedidos=sum(day.pedidos for day in days),
        produtos_centavos=sum(day.produtos_centavos for day in days),
        frete_centavos=sum(day.frete_centavos for day in days),
        faturamento_centavos=sum(day.faturamento_centavos for day in days),
    )
    if any(abs(value) > MAX_SAFE_INTEGER for value in totals.model_dump().values()):
        raise SourceUnavailable
    return SalesReport(
        revisao=revision["revisao"],
        versao=revision["versao"],
        inicio=start,
        fim=end,
        totais=totals,
        dias=days,
    )


def read_products(
    dsn: str, start: date, end: date, expected: UUID | None = None
) -> ProductsReport:
    today = sales_cutoff(start, end)
    with published_snapshot(dsn, expected) as (db, revision):
        # Conferir a mesma revisão antes de agrupar. Um item futuro gratuito,
        # incompleto ou fora dos 50 primeiros também compromete o relatório.
        if end > today:
            future = db.execute(
                "SELECT 1 FROM farma.ds_bi_itens WHERE data BETWEEN %s AND %s LIMIT 1",
                (max(start, today + timedelta(days=1)), end),
            ).fetchone()
            if future is not None:
                raise FutureSales
        rows = db.execute(
            """WITH itens AS (
                 SELECT nullif(btrim(produto_codigo), '') AS codigo,
                        nullif(btrim(produto_nome), '') AS nome,
                        quantidade, receita_item,
                        coalesce(quantidade > 0 AND receita_item >= 0, false) AS completo
                 FROM farma.ds_bi_itens
                 WHERE data BETWEEN %s AND %s
               ), produtos AS (
                 SELECT codigo, coalesce(min(nome), 'Produto não identificado') AS nome,
                        sum(quantidade) FILTER (WHERE completo) AS unidades,
                        sum(receita_item) FILTER (WHERE completo) AS receita,
                        count(*) FILTER (WHERE NOT completo) AS incompletos,
                        count(*) AS itens
                 FROM itens
                 GROUP BY codigo, CASE WHEN codigo IS NULL THEN lower(nome) END
               )
               SELECT codigo, nome, unidades, receita,
                      count(codigo) FILTER (WHERE unidades IS NOT NULL) OVER () AS produtos_com_codigo,
                      sum(itens) FILTER (WHERE codigo IS NULL) OVER () AS itens_sem_codigo,
                      sum(incompletos) OVER () AS itens_incompletos,
                      sum(unidades) OVER () AS total_unidades,
                      sum(receita) OVER () AS total_receita
               FROM produtos
               ORDER BY unidades DESC NULLS LAST, receita DESC NULLS LAST, codigo, nome
               LIMIT %s""",
            (start, end, PRODUCT_LIMIT),
        ).fetchall()
    summary = rows[0] if rows else {}
    ranking = [
        ProductRow(
            codigo=row["codigo"],
            nome=row["nome"],
            unidades=row["unidades"],
            receita_centavos=integer(row["receita"], 100),
        )
        for row in rows
        if row["unidades"] is not None
    ]
    return ProductsReport(
        revisao=revision["revisao"],
        versao=revision["versao"],
        inicio=start,
        fim=end,
        produtos_com_codigo=summary.get("produtos_com_codigo", 0),
        itens_sem_codigo=int(summary.get("itens_sem_codigo") or 0),
        itens_incompletos=int(summary.get("itens_incompletos") or 0),
        unidades=summary.get("total_unidades") or Decimal(0),
        receita_centavos=integer(summary.get("total_receita") or Decimal(0), 100),
        ranking=ranking,
    )


def _can_execute(db, signature: str) -> bool:
    row = db.execute(
        "SELECT has_function_privilege(current_user, to_regprocedure(%s), 'EXECUTE') AS presente",
        (signature,),
    ).fetchone()
    return bool(row and row["presente"])


def _shared_attribution(db):
    # Não misturar o resumo antigo com a pesquisa nova durante uma atualização.
    row = db.execute(
        """SELECT to_regprocedure('farma.ds_atribuicao_linhas_v2(date,date)') IS NOT NULL
             AND has_function_privilege(current_user,to_regprocedure(%s),'EXECUTE')
             AND has_function_privilege(current_user,to_regprocedure(%s),'EXECUTE') AS presente""",
        ("farma.ds_atribuicao_periodo_v2(date,date,boolean)",
         "farma.ds_metricas_pedidos_anuncios_v3(date,date,text,text)"),
    ).fetchone()
    return bool(row and row["presente"])


def _ads_rows(db, start, end, summary, limit, *, by_click):
    # A v1 filtra por abertura e emissão. Sem a v2 só há prova de veiculação.
    if by_click:
        attribution = """a.pedidos, a.receita, a.primeiros, a.parciais, a.compradores
           FROM farma.ds_veiculacao_meta_v4(%s,%s,%s) m
           LEFT JOIN farma.ds_atribuicao_periodo_v2(%s,%s,%s) a
             ON (m.conta_id,m.moeda,m.fuso,m.politica_atribuicao)
              = (a.conta_id,a.moeda,a.fuso,a.politica_atribuicao)
            AND m.anuncio_id IS NOT DISTINCT FROM a.ad"""
        params = (start, end, summary) * 2
    else:
        attribution = """NULL AS pedidos, NULL AS receita, NULL AS primeiros,
                  NULL AS parciais, NULL AS compradores
           FROM farma.ds_veiculacao_meta_v4(%s,%s,%s) m"""
        params = (start, end, summary)
    rows = db.execute(
        """SELECT m.conta_id, m.moeda, m.fuso, m.politica_atribuicao,
                  m.anuncio_id, m.campanha_nome, m.investimento_comprovado, m.investimento_original,
                  coalesce(m.conversas_meta, m.conversas_meta_informadas) AS conversas,
                  m.fatos_sem_metrica_meta, m.dias_parciais, """ + attribution + """
           ORDER BY m.investimento_comprovado DESC NULLS LAST, m.conta_id,
                    m.moeda, m.fuso, m.politica_atribuicao, m.anuncio_id
           LIMIT %s""",
        (*params, limit + 1),
    ).fetchall()
    return [_ads_row(row) for row in rows[:limit]], len(rows) > limit


def _ads_row(row) -> AdsRow:
    spend, revenue = row["investimento_comprovado"], row["receita"]
    orders, buyers = row["pedidos"], row["compradores"]
    if row["parciais"] != 0 and orders == 0:
        orders = buyers = revenue = None
    media_pending = row["dias_parciais"] != 0
    if media_pending and spend == 0:
        spend = None
    if buyers is not None and (orders is None or not 0 <= buyers <= orders or bool(orders) != bool(buyers)):
        raise SourceUnavailable
    # A v4 conserva o subtotal comprovado e omite o custo do grupo
    # quando gastou com anúncios que não podem ser separados com segurança.
    ambiguous = media_pending and row.get("investimento_original") is None
    comparable = row["moeda"] == "BRL" and spend is not None and not ambiguous

    def cost(count):
        if not comparable or not count:
            return None
        return integer((spend / count).quantize(Decimal(".01"), rounding=ROUND_HALF_UP), 100)

    return AdsRow(
        conta=row["conta_id"], moeda=row["moeda"], fuso=row["fuso"],
        atribuicao=row["politica_atribuicao"], anuncio=row["anuncio_id"],
        campanha=row["campanha_nome"], investimento=spend, conversas=row["conversas"],
        investimento_ambiguo=ambiguous,
        conversas_parciais=bool(row["fatos_sem_metrica_meta"]) or row["conversas"] is None,
        pedidos=integer(orders) if orders is not None else None,
        receita_centavos=integer(revenue, 100) if revenue is not None else None,
        primeiras_compras=integer(row["primeiros"]) if row["primeiros"] is not None else None,
        compradores=integer(buyers) if buyers is not None else None,
        cpa_centavos=cost(orders), cac_centavos=cost(buyers),
        roas=(revenue / spend).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
        if comparable and spend and revenue is not None else None,
        cobertura_parcial=(media_pending or row["parciais"] != 0 or orders is None or revenue is None
                           or buyers is None or spend is None),
    )


def _attach_historical_cac(db, first, last, totals):
    if not _can_execute(db, "farma.ds_aquisicao_historica_v1(date,date,boolean)"):
        return False
    rows = db.execute(
        """SELECT a.conta_id, a.moeda, a.fuso, a.politica_atribuicao,
                  a.primeiros, m.investimento_comprovado
           FROM farma.ds_aquisicao_historica_v1(%s,%s,true) a
           JOIN farma.ds_veiculacao_meta_v4(%s,%s,true) m
           USING (conta_id, moeda, fuso, politica_atribuicao)""",
        (first, last, first, last),
    ).fetchall()
    observed = {
        (r["conta_id"], r["moeda"], r["fuso"], r["politica_atribuicao"]): r for r in rows
    }
    for total in totals:
        row = observed.get((total.conta, total.moeda, total.fuso, total.atribuicao))
        if total.investimento_ambiguo or row is None or row["primeiros"] is None:
            continue
        total.novos_clientes_historicos = integer(row["primeiros"])
        if row["moeda"] == "BRL" and row["investimento_comprovado"] is not None and row["primeiros"]:
            total.cac_historico_centavos = integer(
                (row["investimento_comprovado"] / row["primeiros"]).quantize(
                    Decimal(".01"), rounding=ROUND_HALF_UP
                ),
                100,
            )
    return True


def read_ads(
    dsn: str, start: date, end: date, expected: UUID | None = None, *, aggregates: Path | None = None
) -> AdsReport:
    with published_snapshot(dsn, expected) as (db, revision):
        db.execute("SET LOCAL statement_timeout = '22s'")
        by_click = _shared_attribution(db)
        totals, limited = _ads_rows(db, start, end, True, 50, by_click=by_click)
        if limited:
            raise SourceUnavailable
        ads, ads_limited = _ads_rows(db, start, end, False, 100, by_click=by_click) if totals else ([], False)
        historical_cac = _attach_historical_cac(db, start, end, totals) if totals else False
    state = "com_veiculacao" if totals else "cobertura_incompleta"
    if not totals and aggregates and source_receipts.confirmed_no_media(
        aggregates, revision["revisao"], revision["versao"], start, end
    ):
        state = "sem_veiculacao"
    feed = source_receipts.period_result(aggregates, revision["revisao"], start, end) if aggregates and totals else None
    if feed and feed["versao"] == revision["versao"]:
        for total in totals:
            group = [total.conta, total.moeda, total.fuso, total.atribuicao]
            if total.investimento_ambiguo or feed.get("grupo") != group:
                continue
            historical_cac = True
            if feed.get("conferencia_pedidos") and feed.get("situacao_cac") == "historico_incompleto":
                total.novos_clientes_historicos = None
                total.cac_historico_centavos = None
            if not (feed.get("pacotes_conciliados") or feed.get("apuracao_integral")):
                continue
            if (feed["investimento_brl"] is None or total.investimento != Decimal(feed["investimento_brl"])
                    or feed["conversas"] is None or total.conversas != Decimal(feed["conversas"])
                    or feed["pedidos"] is None or feed["receita"] is None):
                continue
            cents = integer(Decimal(feed["receita"]), 100)
            if total.pedidos not in (None, feed["pedidos"]) or total.receita_centavos not in (None, cents):
                continue
            def rounded(value):
                return Decimal(value).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
            # O recibo histórico não comprova a coorte por clique. Nem uma
            # apuração integral desse recibo substitui o resultado da v2.
            if feed.get("novos_clientes") is not None:
                total.novos_clientes_historicos = feed["novos_clientes"]
                total.cac_historico_centavos = integer(rounded(feed["cac"]), 100) if feed.get("cac") is not None else None
    return AdsReport(
        situacao_midia=state,
        revisao=revision["revisao"], versao=revision["versao"], inicio=start, fim=end,
        totais=totals, anuncios=ads, anuncios_limitados=ads_limited,
        cac_historico_disponivel=historical_cac,
    )


def read_ad_orders(
    dsn: str, start: date, end: date, kind: str, identifier: str,
    expected: UUID | None = None,
) -> AdOrdersReport:
    with published_snapshot(dsn, expected) as (db, revision):
        if not _shared_attribution(db):
            return AdOrdersReport(
                revisao=revision["revisao"], versao=revision["versao"], inicio=start, fim=end,
                fonte_disponivel=False, encontrado=False, cobertura="sem_evidencia", limitado=False, pedidos=[],
            )
        rows = db.execute(
            """SELECT anuncio, campanha, presente, completa, clique, conversa, emissao, vinculo, receita
               FROM farma.ds_metricas_pedidos_anuncios_v3(%s,%s,%s,%s)""",
            (start, end, kind, identifier),
        ).fetchall()
    limited = sum(row["emissao"] is not None for row in rows) > 100
    if not any(row["presente"] for row in rows):
        coverage = "sem_evidencia"
    elif limited or any(not row["completa"] for row in rows):
        coverage = "parcial"
    else:
        coverage = "completa"
    return AdOrdersReport(
        revisao=revision["revisao"], versao=revision["versao"], inicio=start, fim=end,
        encontrado=bool(rows), cobertura=coverage, limitado=limited,
        pedidos=[
            AdOrder(
                anuncio=row["anuncio"], campanha=row["campanha"],
                clique=row["clique"], conversa=row["conversa"], emissao=row["emissao"], vinculo=row["vinculo"],
                receita_centavos=integer(row["receita"], 100),
            )
            for row in rows[:100] if row["emissao"] is not None
        ],
    )
