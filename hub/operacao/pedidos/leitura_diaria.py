"""Retoma páginas oficiais por posição e isola registros com HTTP 5xx."""

from order_history import HistoryQuery, identity, page_envelope


def revalidar_posicoes(progresso):
    """Devolve à fila apenas as posições herdadas sem prova de leitura."""
    lidos = progresso["lidos"]
    herdadas = {k: lidos.pop(k) for k in list(lidos) if k != "0"}
    if not herdadas:
        return
    progresso.setdefault("revalidar", {}).update(herdadas)
    # Manter primeiro as pendências, inclusive a página interrompida por 429.
    # Agrupar páginas inteiras sem sobrepor nenhuma posição já pendente.
    faltam = set(map(int, herdadas))
    for pos in sorted(faltam):
        if pos not in faltam:
            continue
        bloco = range(pos, min(pos + 8, progresso["total"]))
        if pos % 8 == 0 and len(bloco) > 1 and faltam.issuperset(bloco):
            progresso["fila"].append([8, pos // 8 + 1])
            faltam.difference_update(bloco)
        else:
            progresso["fila"].append([1, pos + 1])


def ler_dia(
    segmento,
    dia,
    anterior,
    ler,
    aceitar,
    disponivel,
    *,
    relatar=None,
    invalidar=None,
    comprovado=False,
    observar_ancora=None,
):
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
            if capa.get("segmento", "").upper() != segmento or not consulta.contains(
                capa.get("emissao")
            ):
                raise ValueError("DATA_OU_SEGMENTO_DIVERGENTE")
        return linhas, total

    def pagina(tamanho, numero, etapa="pagina"):
        consulta = HistoryQuery(segmento, dia, dia, tamanho)
        status, dados = ler(consulta, numero)
        # O adaptador converte exclusivamente o 404 oficial sem pedidos
        # da página inicial em envelope vazio. Nunca aceitar linhas de erro.
        vazio = (
            status == 404
            and numero == 1
            and isinstance(dados, dict)
            and dados.get("pedidos") == []
            and dados.get("totalRegistros") == 0
        )
        if dados is not None and (status == 200 or vazio):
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
        if segmento == "PET" and not comprovado:
            revalidar_posicoes(anterior)
    if amostra is None:
        return anterior, False
    linhas, total = amostra
    primeiro = identity(linhas[0]["capa"]["id"]) if linhas else ""
    if not anterior or (anterior["total"], anterior["primeiro"]) != (total, primeiro):
        anterior = {
            "total": total,
            "primeiro": primeiro,
            "lidos": {},
            "fila": [[8, i] for i in range(1, (total + 7) // 8 + 1)],
        }
    lidos = anterior["lidos"]
    if linhas and observar_ancora is not None:
        observar_ancora(primeiro, linhas[0], "0" in lidos)
    revalidar = anterior.get("revalidar", {})
    fila = list(anterior["fila"])
    # Um GET adicional por dia e somente para uma posição pendente na entrada.
    # A meia-noite seguinte pode ser inclusiva. Validar no período original.
    alternativa_usada = False
    pendentes_entrada = {n for t, n in fila if t == 1}

    def consultar_posicao(n):
        from datetime import date, timedelta

        class DatasCivis(HistoryQuery):
            @property
            def api_end(self):
                return (date.fromisoformat(dia) + timedelta(days=1)).isoformat()

        status, dados = ler(DatasCivis("PET", dia, dia, 1), n)
        if status != 200 or dados is None:
            return status, None
        original = HistoryQuery("PET", dia, dia, 1)
        linhas, contagem, _ = page_envelope(dados, original, n)
        if contagem != total or len(linhas) != 1:
            return 0, None
        capa = linhas[0]["capa"]
        oid = identity(capa["id"])
        if (
            capa.get("segmento", "").upper() != "PET"
            or not original.contains(capa.get("emissao"))
            or (n == 1) != (oid == primeiro)
            or any(k != str(n - 1) and v == oid for k, v in lidos.items())
            or lidos.get(str(n - 1), oid) != oid
        ):
            return 0, None
        return 200, (linhas, contagem)

    repetir = []
    while fila and disponivel():
        tamanho, numero = fila.pop(0)
        try:
            status, resposta = pagina(tamanho, numero)
            if (
                segmento == "PET"
                and tamanho == 1
                and numero in pendentes_entrada
                and lidos.get("0") == primeiro
                and status in (404, 500)
                and resposta is None
                and not alternativa_usada
                and disponivel()
            ):
                alternativa_usada = True
                status, resposta = consultar_posicao(numero)
        except (ValueError, TimeoutError, OSError):
            status, resposta = 0, None
        if resposta is None:
            if status == 429:
                # A próxima rodada confere a âncora antes de retomar esta página.
                fila.insert(0, [tamanho, numero])
                break
            if tamanho > 1 and status == 500:
                inicio = (numero - 1) * tamanho + 1
                fila.extend(
                    [1, i] for i in range(inicio, min(total + 1, inicio + tamanho))
                )
            else:
                repetir.append([tamanho, numero])
                if status in (401, 403, 502, 503, 504):
                    break
            continue
        registros, contagem = resposta
        if contagem != total:
            return None, False
        for i, registro in enumerate(registros, start=(numero - 1) * tamanho):
            oid = identity(registro["capa"]["id"])
            if (i == 0) != (oid == primeiro):
                return isolar("ANCORA_DIVERGENTE")
            pos = str(i)
            if revalidar.pop(pos, oid) != oid or lidos.get(pos, oid) != oid:
                return isolar("POSICAO_DIVERGENTE")
            aceitar(oid, registro)
            lidos[pos] = oid
    anterior["fila"] = fila + repetir
    if not revalidar:
        anterior.pop("revalidar", None)
    if anterior["fila"] or not disponivel():
        return anterior, False
    _, fim = pagina(1, 1, "controle_final")
    if fim is None:
        return anterior, False
    mesma_origem = fim[1] == total and (
        not total or identity(fim[0][0]["capa"]["id"]) == primeiro
    )
    if not mesma_origem or (total and lidos.get("0") != primeiro):
        return isolar("ANCORA_DIVERGENTE")
    if total and observar_ancora is not None:
        observar_ancora(primeiro, fim[0][0], False)
    if revalidar or len(lidos) != len(set(lidos.values())) or len(lidos) != total:
        return isolar("POSICOES_DIVERGENTES")
    return anterior, True
