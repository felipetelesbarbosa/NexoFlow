"""Leitura da revisão de vendas FARMA publicada no PostgreSQL."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row
from pydantic import BaseModel, computed_field

DATABASE = "nexoflow_datastudio"
ROLE = "nf_metricas_farma_leitor"
MAX_PERIOD_DAYS = 366
MAX_SAFE_INTEGER = 2**53 - 1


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


def read_sales(
    dsn: str, start: date, end: date, expected: UUID | None = None
) -> SalesReport:
    if not 0 <= (end - start).days < MAX_PERIOD_DAYS:
        raise SourceUnavailable
    today = datetime.now(ZoneInfo("America/Belem")).date()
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
