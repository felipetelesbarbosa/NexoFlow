"""Contratos agregados da conciliação para o Hub e a Central."""

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class RoundSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recibo: UUID
    etapa: str
    corte_belem: datetime
    ambiente: str
    origem: str
    publicado: bool
    execucao_n8n: str | None = None
    estado: str | None = None
    janela_inicio_belem: datetime | None = None
    paginas_lidas: int | None = None
    http_origem: int | None = None
    salas_lidas: int | None = None
    tickets_novos: int | None = None
    rejeitados: int | None = None
    pedidos_conciliados: int | None = None
    pedidos_recuperados: int | None = None
    pedidos_atualizados: int | None = None
    pedidos_oficiais: int | None = None
    observacoes_antigas: int | None = None
    tickets_reconferidos: int | None = None
    casos_ambiguos: int | None = None
    encaminhados_historico: int | None = None
    consultas_api: dict[str, int] = Field(default_factory=dict)
    pendencias: dict[str, int] = Field(default_factory=dict)
    paginacao_completa: bool | None = None
    proxima_pagina: int | None = None
    paginas_confirmadas: int | None = None
    inicio: date | None = None
    fim: date | None = None


class PublicationSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: UUID
    version: int
    manifest_hash: str
    state: str
    source_sha: str | None = None


class HybridSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rodadas: dict[str, RoundSummary] = Field(default_factory=dict)
    janelas_pendentes: int = 0
    publicacao: PublicationSummary | None = None
