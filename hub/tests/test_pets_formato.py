"""Página unitária pendente. A segunda leitura não muda a janela civil."""

from copy import deepcopy

import pytest
from operacao.pedidos.leitura_diaria import ler_dia

DIA = "2026-12-14"


@pytest.mark.parametrize(
    "caso",
    ["novo", "duplicado", "dia", "total", "vazio", "404", "500", "429", "orcamento"],
)
@pytest.mark.parametrize("primeira_falha", [404, 500])
def test_recuperar_posicao(caso, primeira_falha):
    anterior = {"primeiro": "1", "total": 2, "fila": [[1, 2]], "lidos": {"0": "1"}}
    chamadas = []
    aceitos = []

    def ler(q, p):
        chamadas.append((q.start, q.api_end, p))
        oid, data, total = p, DIA, 2
        if p == 2:
            if q.api_end != "2026-12-15":
                return primeira_falha, None
            if caso in ("404", "500", "429"):
                return int(caso), None
            if caso == "duplicado":
                oid = 1
            if caso == "dia":
                data = q.api_end
            if caso == "total":
                total = 3
            if caso == "vazio":
                total = 0
        linhas = (
            [
                {
                    "capa": {
                        "segmento": "PET",
                        "emissao": data + "T12:00:00-03:00",
                        "id": str(oid),
                    }
                }
            ]
            if total
            else []
        )
        return 200, dict(
            pedidos=linhas, totalRegistros=total, totalPaginas=total, pagina=p, limite=1
        )

    def disponivel():
        return caso != "orcamento" or len(chamadas) < 2

    parcial, ok = ler_dia(
        "PET",
        DIA,
        deepcopy(anterior),
        ler,
        lambda oid, _: aceitos.append(oid),
        disponivel,
    )
    assert ok == (caso == "novo")
    assert aceitos == (["2"] if ok else [])
    if not ok:
        assert parcial == anterior
    assert sum(f == "2026-12-15" for _, f, _ in chamadas) == int(caso != "orcamento")
