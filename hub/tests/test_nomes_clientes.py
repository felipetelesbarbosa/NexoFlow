"""Exemplos sintéticos. O campo de nome nunca fornece uma identidade alternativa."""

import pytest
from nexoflow_hub.nomes_clientes import limpar_nome_cliente


@pytest.mark.parametrize(
    "sufixo",
    [
        "--Quint",
        " Quint",
        "--Quint Rg",
        "-Ag",
        "--Quintrg",
        "-Quint...",
        " – AG",
        " (Quint)",
        " - Quint - RG",
        " - RG",
        " (IND)",
        " --Quintino",
        " - PRAZO DE VALIDADE LONGO",
        " —Quint…",
        " --QUINT RG.",
        " -Ag -Quint",
    ],
)
def test_anotacao(sufixo):
    assert limpar_nome_cliente("  Ana   Exemplo  " + sufixo) == "Ana Exemplo"


@pytest.mark.parametrize(
    "nome",
    [
        "Ana Quintana",
        "Ana Quintino",
        "Ana Quintero",
        "Ana-Aguiar",
        "Ana-Maria",
        "Ana de Sá",
        "Quintino Exemplo",
        "Agnes Exemplo",
        "Ana Quinta",
        "Ana Braga",
    ],
)
def test_preserva_nome(nome):
    assert limpar_nome_cliente(nome) == nome


@pytest.mark.parametrize(
    "nome", [None, "", "--Quint", "--Quintrg", "AG", "Nome desconhecido", "  "]
)
def test_nao_inventa_nome(nome):
    assert limpar_nome_cliente(nome) is None


@pytest.mark.parametrize("nome", ["Exemplo--Quint Rg", "Exemplo-Ag", "Exemplo", None])
def test_idempotente(nome):
    resultado = limpar_nome_cliente(nome)
    assert limpar_nome_cliente(resultado) == resultado


@pytest.mark.parametrize(
    "entrada,saida",
    [
        ("Ana-Quint---Silva", "Ana Silva"),
        ("-Quint---Ana Silva", "Ana Silva"),
        ("Ana --Quintrg-- Silva", "Ana Silva"),
        ("Ana --Quint Rg Silva", "Ana Silva"),
        ("Ana -Ag Silva", "Ana Silva"),
        ("Ana -Ag -Quint---Silva", "Ana Silva"),
        ("Ana -Quint---RG Silva", "Ana Silva"),
        ("Ana-Quintana Silva", "Ana-Quintana Silva"),
        ("Ana-Aguiar Silva", "Ana-Aguiar Silva"),
        ("Ana Quint Silva", "Ana Quint Silva"),
        ("Ana -Agatha", "Ana -Agatha"),
        ("Ana --Quint-RGomes", "Ana RGomes"),
        ("Nome desconhecido --Quint---", None),
        ("-Quint---", None),
    ],
)
def test_marcadores_internos(entrada, saida):
    assert limpar_nome_cliente(entrada) == saida
    assert limpar_nome_cliente(saida) == saida
