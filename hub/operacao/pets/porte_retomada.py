"""Porte reproduzível dos três módulos PET de dezembro, sem acesso à rede."""

from hashlib import sha256

VERSOES = {
    "diario": (
        "f363ec398a81b00b8999c7a23ea5ca5439d891d4525ab9cc444538464710c158",
        "f8785b9540cd4e2e146eabffdaabe86d3eebc7ce8a479240e19088880669829e",
    ),
    "analytics": (
        "58ff27b3cf801d540ed9e40576a1f95a06a924788102b2af33c165cde5a8977e",
        "81f6e8d0dcfb1b81cdeeeec67f85c4ec8fa346fe90551cf1e528fdf3f1c51577",
    ),
    "recompra": (
        "ec5dafd37e473364646b6296a71dbddd0b553758e47ee533909f77ee6b8bd2d6",
        "ce241bd185c0929edb71a4f997fe7bc2af9ec82ba245c40c65a514946c577f52",
    ),
}

TROCAS = {
    "diario": (
        ("500 <= status < 600", "status == 500"),
        ("(401, 403, 429)", "(401, 403, 429, 502, 503, 504)"),
    ),
    "analytics": (
        ("(erro.status >= 500 or erro.status == 0)", "erro.status == 500"),
        (
            "erro.status in (401, 403, 429)",
            "erro.status in (0, 401, 403, 429, 502, 503, 504)",
        ),
    ),
    "recompra": (
        (
            'if report["unmatched"] or report["awaiting_no_retry"]',
            'if report["failed_no_retry"] or report["unmatched"] or report["awaiting_no_retry"]',
        ),
    ),
}


def portar(modulo: str, original: bytes) -> bytes:
    antes, depois = VERSOES[modulo]
    atual = sha256(original).hexdigest()
    if atual == depois:
        return original
    if atual != antes:
        raise ValueError("Revisão de origem divergente")
    texto = original.decode()
    for trecho, substituto in TROCAS[modulo]:
        if texto.count(trecho) != 1:
            raise ValueError("Trecho ausente ou ambíguo")
        texto = texto.replace(trecho, substituto)
    nova = texto.encode()
    if sha256(nova).hexdigest() != depois:
        raise ValueError("Resultado divergente")
    compile(nova, modulo, "exec")
    return nova


def portar_datas(original: bytes) -> bytes:
    """Replica apenas a reconsulta no leitor instalado com interface legada."""
    from pathlib import Path

    esperado = "df05cc27d1b470314ab06b85e2593359d4f7dfc8a7394c7c1ccf59a9d50c61bc"
    if sha256(original).hexdigest() == esperado:
        return original
    codigo = portar("diario", original).decode()
    arquivo = Path(__file__).resolve().parents[1] / "pedidos" / "leitura_diaria.py"
    fonte = arquivo.read_text(encoding="utf-8")
    inicio = fonte.index("    # Um GET adicional")
    fim = fonte.index("    repetir = []", inicio)
    codigo = codigo.replace("    repetir = []", fonte[inicio:fim] + "    repetir = []", 1)
    ponto = "            status, resposta = pagina(tamanho, numero)\n"
    bloco = fonte.split(ponto, 1)[1].split("        except (ValueError", 1)[0]
    resultado = codigo.replace(ponto, ponto + bloco, 1).encode()
    if sha256(resultado).hexdigest() != esperado:
        raise ValueError("Porte de datas divergente")
    compile(resultado, "diario", "exec")
    return resultado
