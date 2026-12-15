"""Prepara somente os três módulos de exibição em cópia privada da Central."""

import hashlib
from pathlib import Path

ORIGENS = {
    "clientes.py": "f2b9e5deafcc86c90c4510626518f2742bf84f16d61bca3982bef82f06ad50d5",
    "delivery_pets.py": "5986081400587b9c273f4e3d6f8070a802d2f99c0de11d01ff06673697f6c3b7",
    "nomes_clientes.py": "817c54aec447a0cee4fb0e8fe9b939eab4f98d89709e97dceeaac077a927a615",
}


def preparar(origem: Path, destino: Path, higiene: Path) -> None:
    arquivos = {nome: (origem / nome).read_bytes() for nome in ORIGENS}
    for nome, dados in arquivos.items():
        if hashlib.sha256(dados).hexdigest() != ORIGENS[nome]:
            raise ValueError(f"Revisar a origem de {nome} antes do porte")
    arquivos["nomes_clientes.py"] = higiene.read_bytes()
    linha = b"            linha[0] = limpar_nome_cliente(nomes.get(linha[0]))"
    flag = b"nomes_em_conferencia=permitir and not nomes"
    for nome, antes, depois in (
        (
            "clientes.py",
            linha,
            linha + b"\n            if permitir_nomes and not linha[0]:\n"
            b"                nomes_em_conferencia = True",
        ),
        (
            "delivery_pets.py",
            flag,
            b"nomes_em_conferencia=permitir and (not nomes or any("
            b"not linha[0] for linha in rows[(pagina-1)*50:pagina*50] + destaques))",
        ),
    ):
        if arquivos[nome].count(antes) != 1:
            raise ValueError(f"Trecho inconsistente em {nome}")
        arquivos[nome] = arquivos[nome].replace(antes, depois)
    for nome, dados in arquivos.items():
        compile(dados, nome, "exec")
    destino.mkdir()
    for nome, dados in arquivos.items():
        (destino / nome).write_bytes(dados)


if __name__ == "__main__":
    import argparse

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("origem", type=Path)
    cli.add_argument("destino", type=Path)
    args = cli.parse_args()
    preparar(
        args.origem,
        args.destino,
        Path(__file__).resolve().parents[1] / "hub/nexoflow_hub/nomes_clientes.py",
    )
