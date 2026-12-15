import runpy
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

modulo = runpy.run_path(str(Path(__file__).resolve().parents[2] / "scripts/portar_cobertura_metricas.py"))


def test_sem_linha_nao_e_venda_zero():
    namespace = {"CoverageDay": SimpleNamespace, "Coverage": SimpleNamespace}
    exec(modulo["COBERTURA"], namespace)
    cobertura = namespace["cobertura_projetada"]
    a, b = date(2024, 12, 1), date(2024, 12, 3)
    vazio = cobertura(a, b, set())
    assert not vazio.tem_valores and vazio.parcial
    assert all(d.situacao == "sem_cobertura" and d.quantidade_desconhecida for d in vazio.dias)
    uma = cobertura(a, b, {a})
    assert uma.tem_valores and uma.parcial and uma.recibos_indisponiveis
    assert [d.situacao for d in uma.dias] == ["parcial", "sem_cobertura", "sem_cobertura"]


def test_porte_rejeita_versao_incompativel(tmp_path):
    for nome in modulo["ORIGENS"]:
        (tmp_path / nome).write_text("outra versao")
    with pytest.raises(ValueError, match="divergente"):
        modulo["preparar"](tmp_path, tmp_path / "saida", tmp_path / "higiene")
    assert not (tmp_path / "saida").exists()


def test_so_timeout_da_consulta_agrupada_permite_contingencia():
    from contextlib import nullcontext

    class Cancelada(Exception):
        diag = SimpleNamespace(message_primary="canceling statement due to statement timeout")

    class Db:
        connection = SimpleNamespace(transaction=nullcontext)

        def execute(self, sql, args=None):
            if sql == "com_itens":
                raise Cancelada
            if sql.startswith("cabecalhos"):
                assert args["offset"] == 50 and args["codigos"] == ["exemplo"]
                return SimpleNamespace(fetchone=lambda: "parcial")
            assert sql.startswith("SET LOCAL statement_timeout")

    env = dict(db=Db(), ambiente="producao", tipo="pedidos-por-cliente", inicio=1, fim=2,
               pagina=2, filtrados={"exemplo": "A"}, agrupar_pedidos=True, consulta="com_itens",
               psycopg=SimpleNamespace(errors=SimpleNamespace(QueryCanceled=Cancelada)),
               _VENDAS_DELIVERY="cabecalhos", SOMENTE_CABECALHOS=modulo["CABECALHOS"])
    codigo = "if True:\n" + modulo["CONSULTA"]
    exec(codigo, env)
    assert env["dados"] == "parcial"
    with pytest.raises(Cancelada):
        exec(codigo, dict(env, ambiente="homologacao"))
    Cancelada.diag.message_primary = "user request"
    with pytest.raises(Cancelada):
        exec(codigo, env)
