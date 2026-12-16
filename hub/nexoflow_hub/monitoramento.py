"""Projeção privada e somente leitura das rotinas compartilhadas."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel

ROTINAS = {
    "producao": {
        "NfInfraMonitor01": "Infraestrutura",
        "NfApiEnvio081700": "Resumo da API FarmaLíder",
        "NfApiMonitorProd": "Coleta de erros da API FarmaLíder",
    },
    "homologacao": {
        "NfInfraHmlTest01": "Infraestrutura",
        "NfApiMonitorHml1": "Coleta de erros da API FarmaLíder",
    },
}
MAX_SIZE = 1024 * 1024
MAX_HISTORY = 120
MAX_NUMBER = 2**53 - 1
MAX_DATE = 8_640_000_000_000


class Entrega(BaseModel):
    destino: str
    estado: str | None
    hora: int | None
    tentativas_falhas: int | None


class Execucao(BaseModel):
    id: int
    hora: int | None
    status: str | None
    modo: str | None
    resultado: str | None
    erros: int | None
    envios: int | None
    duracao_ms: int | None
    entregas: list[Entrega]


class Rotina(BaseModel):
    id: str
    nome: str
    env: str
    agenda: str | None
    ativa: bool
    consulta_entregas: bool | None
    execucoes: list[Execucao]


class Monitoramento(BaseModel):
    ambiente: str
    atualizado: int | None
    rotinas: list[Rotina]


def inteiro(valor, limite=MAX_NUMBER):
    if isinstance(valor, str) and valor.isascii() and valor.isdecimal() and len(valor) <= 16:
        valor = int(valor)
    return valor if type(valor) is int and 0 <= valor <= limite else None


def escolha(valor, opcoes):
    return valor if isinstance(valor, str) and valor in opcoes else None


def entrega(recibo, indice):
    return Entrega(
        destino=escolha(recibo.get("destino"), {"Responsável", "TI"}) or f"Destinatário {indice}",
        estado=escolha(recibo.get("estado"), {"aceito", "entregue", "pendente", "falha"}),
        hora=inteiro(recibo.get("hora"), MAX_DATE),
        tentativas_falhas=inteiro(recibo.get("tentativas_falhas")),
    )


def execucao(registro):
    identidade = inteiro(registro.get("id"))
    if identidade is None:
        raise ValueError("EXECUCAO_INVALIDA")
    recibos = registro.get("entregas")
    if recibos is not None and not isinstance(recibos, list):
        raise ValueError("ENTREGAS_INVALIDAS")
    return Execucao(
        id=identidade,
        hora=inteiro(registro.get("hora"), MAX_DATE),
        status=escolha(registro.get("status"), {"success", "error", "running", "canceled", "waiting"}),
        modo=escolha(registro.get("modo"), {"trigger", "cli", "manual"}),
        resultado=escolha(registro.get("resultado"), {
            "sem_mudanca", "falha", "recuperacao", "lembrete", "validado", "concorrente",
            "acumulado", "alerta", "teste", "hml_ok", "sem_erros", "sem_envio", "recuperado", "enviado",
        }),
        erros=inteiro(registro.get("erros")),
        envios=inteiro(registro.get("envios")),
        duracao_ms=inteiro(registro.get("duracao_ms")),
        entregas=[
            entrega(recibo, indice)
            for indice, recibo in enumerate((recibos or [])[:20], 1)
        ],
    )


def montar_rotina(raw, identidade, ambiente, nome):
    ativa, execucoes = raw.get("ativa"), raw.get("execucoes")
    if type(ativa) is not bool or not isinstance(execucoes, list):
        raise ValueError("ROTINA_INVALIDA")
    entregas = raw.get("consulta_entregas")
    return Rotina(
        id=identidade, nome=nome, env=ambiente,
        agenda=escolha(raw.get("agenda"), {"30 * * * * *", "0 24 * * * *", "0 0 8,17 * * *"}),
        ativa=ativa, consulta_entregas=entregas if type(entregas) is bool else None,
        execucoes=[execucao(e) for e in execucoes[:MAX_HISTORY]],
    )


def ler_monitoramento(caminho_infra: Path | None, ambiente: str) -> Monitoramento:
    if caminho_infra is None:
        raise ValueError("PROJECAO_NAO_CONFIGURADA")
    with caminho_infra.with_name("monitoramento.json").open("rb") as arquivo:
        conteudo = arquivo.read(MAX_SIZE + 1)
    if len(conteudo) > MAX_SIZE:
        raise ValueError("PROJECAO_EXCEDE_LIMITE")
    dados = json.loads(conteudo)
    if not isinstance(dados, dict) or not isinstance(dados.get("rotinas"), list):
        raise ValueError("PROJECAO_INVALIDA")
    env = "prod" if ambiente == "producao" else "hml"
    autorizadas = ROTINAS[ambiente]
    rotinas = {}
    for raw in dados["rotinas"]:
        identidade = raw.get("id")
        if raw.get("env") != env or not isinstance(identidade, str) or identidade not in autorizadas:
            continue
        if identidade in rotinas:
            raise ValueError("ROTINA_DUPLICADA")
        rotinas[identidade] = montar_rotina(raw, identidade, env, autorizadas[identidade])
    return Monitoramento(
        ambiente=ambiente,
        atualizado=inteiro(dados.get("atualizado"), MAX_DATE),
        rotinas=[rotinas[i] for i in autorizadas if i in rotinas],
    )
