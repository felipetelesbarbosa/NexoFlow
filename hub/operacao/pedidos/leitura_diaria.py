"""Retoma páginas oficiais por posição e isola registros com HTTP 5xx."""
from order_history import HistoryQuery, identity, page_envelope


def ler_dia(segmento, dia, anterior, ler, aceitar, disponivel, *, relatar=None, invalidar=None):
    def isolar(motivo):
        if invalidar is not None:
            invalidar(motivo)
        return None, False

    def conferir(dados, consulta, numero):
        tamanho = consulta.limit
        linhas, total, _ = page_envelope(dados, consulta, numero)
        esperado = min(tamanho, max(0, total - (numero - 1) * tamanho))
        if len(linhas) != esperado:
            raise ValueError("PAGINA_INCOMPLETA")
        for linha in linhas:
            capa = linha["capa"]
            if capa.get("segmento", "").upper() != segmento or not consulta.contains(capa.get("emissao")):
                raise ValueError("DATA_OU_SEGMENTO_DIVERGENTE")
        return linhas, total

    def pagina(tamanho, numero, etapa="pagina"):
        consulta = HistoryQuery(segmento, dia, dia, tamanho)
        status, dados = ler(consulta, numero)
        if dados is not None:
            try:
                return status, conferir(dados, consulta, numero)
            except (ValueError, KeyError, AttributeError, TypeError):
                if relatar is None:
                    raise
        if relatar is not None:
            relatar(etapa, tamanho, numero, status)
        return status, None

    if not disponivel():
        return anterior, False
    _, amostra = pagina(1, 1, "controle_inicial")
    if anterior and anterior["total"] is not None:
        # O total correto não comprova qual pedido ocupa cada posição.
        for pos, oid in anterior["lidos"].items():
            if (
                not pos.isascii()
                or not pos.isdecimal()
                or str(int(pos)) != pos
                or int(pos) >= anterior["total"]
            ):
                return isolar("POSICAO_INVALIDA")
            if (pos == "0") != (oid == anterior["primeiro"]):
                return isolar("ANCORA_DIVERGENTE")
    if amostra is None:
        return anterior, False
    linhas, total = amostra
    primeiro = identity(linhas[0]["capa"]["id"]) if linhas else ""
    if not anterior or (anterior["total"], anterior["primeiro"]) != (total, primeiro):
        anterior = {"total": total, "primeiro": primeiro, "lidos": {},
                    "fila": [[8, i] for i in range(1, (total + 7) // 8 + 1)]}
    lidos = anterior["lidos"]
    fila = list(anterior["fila"])
    repetir = []
    while fila and disponivel():
        tamanho, numero = fila.pop(0)
        try:
            status, resposta = pagina(tamanho, numero)
        except (ValueError, TimeoutError, OSError):
            status, resposta = 0, None
        if resposta is None:
            if status == 429:
                # A próxima rodada confere a âncora antes de retomar esta página.
                fila.insert(0, [tamanho, numero])
                break
            if tamanho > 1 and 500 <= status < 600:
                inicio = (numero - 1) * tamanho + 1
                fila.extend([1, i] for i in range(inicio, min(total + 1, inicio + tamanho)))
            else:
                repetir.append([tamanho, numero])
                if status in (401, 403):
                    break
            continue
        registros, contagem = resposta
        if contagem != total:
            return None, False
        for i, registro in enumerate(registros, start=(numero - 1) * tamanho):
            oid = identity(registro["capa"]["id"])
            if (i == 0) != (oid == primeiro):
                return isolar("ANCORA_DIVERGENTE")
            aceitar(oid, registro)
            lidos[str(i)] = oid
    anterior["fila"] = fila + repetir
    if anterior["fila"] or not disponivel():
        return anterior, False
    _, fim = pagina(1, 1, "controle_final")
    if fim is None:
        return anterior, False
    mesma_origem = fim[1] == total and (not total or identity(fim[0][0]["capa"]["id"]) == primeiro)
    if not mesma_origem or (total and lidos.get("0") != primeiro):
        return isolar("ANCORA_DIVERGENTE")
    if len(lidos) != len(set(lidos.values())) or len(lidos) != total:
        return isolar("POSICOES_DIVERGENTES")
    return anterior, True
