"""Higiene de exibição dos nomes autorizados para o Métricas FARMA e PET."""

import re

# Expressão comum à busca PostgreSQL e à apresentação Python. Um hífen
# autoriza apenas o marcador completo. Preservar nomes como Quintana e Aguiar.
SUFIXO_CLIENTE = (
    r"(\s+IND\.?(?=\s*($|[-–—(]))|"
    r"\s*[-–—]+\s*(QUINTINO|RG|PRAZO\s+DE\s+VALIDADE\s+LONGO|IND(U[SÚ]STRIA)?)\M|"
    r"\s+\((IND(U[SÚ]STRIA)?\.?|QUINTINO|RG|PRAZO\s+DE\s+VALIDADE\s+LONGO)\)\s*$|"
    r"([\s(–—-]+(QUINT([\s.–—-]*RG)?|AG)([.)…\s–—-]*$|\s*[-–—]+\s*(RG|IND|AG|QUINT)\M)))"
)
_sufixo = re.compile(SUFIXO_CLIENTE.replace(r"\M", r"\b"), re.IGNORECASE)
_marcador = re.compile(
    r"(?:quint(?:[.\s-]*rg)?|ag|nome desconhecido|desconhecido|sem nome|não informado)[.…]*",
    re.IGNORECASE,
)


def limpar_nome_cliente(nome: str | None) -> str | None:
    if not nome:
        return None
    texto = " ".join(nome.split())
    while texto:
        trecho = _sufixo.search(texto)
        if trecho is None:
            break
        texto = texto[: trecho.start()].rstrip(" -–—")
    texto = texto.rstrip(" -–—")
    return None if not texto or _marcador.fullmatch(texto) else texto
