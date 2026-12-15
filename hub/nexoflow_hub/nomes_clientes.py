"""Higiene de exibição dos nomes autorizados para o Métricas FARMA e PET."""

import re

# Expressão comum à busca PostgreSQL e à apresentação Python. Um hífen
# autoriza apenas o marcador completo. Preservar nomes como Quintana e Aguiar.
# Remover só a anotação delimitada. Manter o texto seguinte, inclusive
# sobrenomes legítimos. O fim de palavra impede consumir Aguiar e Quintana.
INTERNO_CLIENTE = (
    r"[-–—]+\s*(QUINT([.\s–—-]*RG)?|AG)\M[.…]*"
    r"([-–—]+(?![-–—]|(QUINT|AG)\M))?"
)
_interno = re.compile(INTERNO_CLIENTE.replace(r"\M", r"\b"), re.IGNORECASE)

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
    texto = " ".join(_interno.sub(" ", nome).split())
    while texto:
        trecho = _sufixo.search(texto)
        if trecho is None:
            break
        texto = texto[: trecho.start()].rstrip(" -–—")
    texto = texto.rstrip(" -–—")
    return None if not texto or _marcador.fullmatch(texto) else texto
