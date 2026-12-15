"""Gera uma camada da Central conferida com os leitores e as permissões originais."""
from hashlib import sha256
from pathlib import Path

ORIGENS = {
    "nomes_clientes.py": "06e0d1307c2a66b03099ab7976242a18be2ef625c4d8540103f7c7f8645882d2",
    "clientes.py": "1dc65ae2dec70150970d46d42f567ef1bf985f6ebe924250df75f1b14cceeb46",
    "metricas.py": "c3bd368be5e2a5174aef82ed87f5269705d7c8629b6f202f7426c1d4ea90d08e",
}

COBERTURA = '''
def cobertura_projetada(inicio, fim, comprovadas):
    """Na projeção sem recibos de cobertura, preservar vendas e sinalizar lacunas."""
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    hoje = datetime.now(ZoneInfo("America/Belem")).date()
    dias = []
    for indice in range((fim - inicio).days + 1):
        dia = inicio + timedelta(days=indice)
        situacao = "parcial" if dia in comprovadas else "sem_cobertura"
        if dia > hoje:
            situacao = "futuro"
        dias.append(CoverageDay(data=dia, situacao=situacao, quantidade_desconhecida=dia <= hoje))
    return Coverage(parcial=True, tem_valores=bool(comprovadas), dias=dias,
                    janelas=[], recibos_indisponiveis=True)

'''
PEDIDOS = '''
        elif tipo == "pedidos-por-cliente" and ambiente == "homologacao":
            from .metricas import cobertura_projetada
            dias = db.execute(
                """SELECT data FROM farma.ds_bi_vendas WHERE data BETWEEN %s AND %s
                   AND (pedidos > 0 OR faturamento_total <> 0)""", (inicio, fim)
            ).fetchall()
            cobertura = cobertura_projetada(inicio, fim, {dia["data"] for dia in dias})
'''



# A projeção agrupada de detalhes pode exceder o prazo ao ler a visão de itens.
# O cabeçalho mantém filtro, total, paginação, chave e snapshot da consulta original.
CABECALHOS = """
, selecionados AS MATERIALIZED (
    SELECT codigo, data, venda_chave, faturamento FROM vendas
    ORDER BY data DESC, venda_chave LIMIT 50 OFFSET %(offset)s
)
SELECT (SELECT to_jsonb(t) FROM totais t) AS resumo,
    (SELECT count(*) FROM vendas) AS quantidade,
    (SELECT jsonb_agg(jsonb_build_array(codigo,data,venda_chave,'Itens em conferência',
        NULL,round(faturamento*100)::bigint) ORDER BY data DESC,venda_chave)
        FROM selecionados) AS linhas,
    (SELECT jsonb_agg(jsonb_build_array(codigo,pedidos,valor)
        ORDER BY valor DESC NULLS LAST,codigo) FROM destaque) AS destaque
"""
CONSULTA = """
        parametros = {"inicio": inicio, "fim": fim, "offset": (pagina-1)*50,
                      "codigos": list(filtrados) if filtrados is not None else None}
        if tipo == "pedidos-por-cliente" and agrupar_pedidos and ambiente == "producao":
            try:
                with db.connection.transaction():
                    db.execute("SET LOCAL statement_timeout = '22s'")
                    dados = db.execute(consulta, parametros).fetchone()
            except psycopg.errors.QueryCanceled as erro:
                if "statement timeout" not in (erro.diag.message_primary or ""):
                    raise
                dados = db.execute(_VENDAS_DELIVERY + SOMENTE_CABECALHOS, parametros).fetchone()
            db.execute("SET LOCAL statement_timeout = '45s'")
        else:
            dados = db.execute(consulta, parametros).fetchone()
"""

def trocar(texto, antigo, novo):
    if texto.count(antigo) != 1:
        raise ValueError("A integração requer revisão")
    return texto.replace(antigo, novo)


def preparar(origem: Path, destino: Path, higiene: Path):
    fontes = {}
    for nome, esperado in ORIGENS.items():
        dados = (origem / nome).read_bytes()
        if sha256(dados).hexdigest() != esperado:
            raise ValueError(f"Revisão de origem divergente em {nome}")
        fontes[nome] = dados.decode()
    clientes = trocar(fontes["clientes.py"], "import SUFIXO_CLIENTE,", "import INTERNO_CLIENTE, SUFIXO_CLIENTE,")
    clientes = trocar(clientes, "regexp_replace(nome, %s ||", (
        "regexp_replace(trim(regexp_replace(regexp_replace(nome, %s, ' ', 'gi'), "
        "'[[:space:]]+', ' ', 'g')), %s ||"
    ))
    clientes = trocar(clientes, "(termos, SUFIXO_CLIENTE),", "(termos, INTERNO_CLIENTE, SUFIXO_CLIENTE),")
    alvo = "            consulta = PEDIDOS_DELIVERY\n"
    inicio = clientes.index("        dados = db.execute(consulta,")
    fim = clientes.index('        linhas = dados.get("linhas")', inicio)
    clientes = trocar(clientes, clientes[inicio:fim], CONSULTA)
    clientes += "\nSOMENTE_CABECALHOS = " + repr(CABECALHOS) + "\n"
    fontes["clientes.py"] = trocar(clientes, alvo, alvo + PEDIDOS)
    metricas = trocar(fontes["metricas.py"], "\ndef read_sales(", COBERTURA + "\ndef read_sales(")
    alvo = "        totais=totals,\n        dias=days,\n"
    fontes["metricas.py"] = trocar(metricas, alvo, alvo + (
        "        cobertura=cobertura_projetada(start, end, {d.data for d in days\n"
        "            if d.pedidos or d.faturamento_centavos}),\n"
    ))
    fontes["nomes_clientes.py"] = higiene.read_text()
    for nome, codigo in fontes.items():
        compile(codigo, nome, "exec")
    destino.mkdir()
    for nome, codigo in fontes.items():
        (destino / nome).write_bytes(codigo.encode())


if __name__ == "__main__":
    import argparse

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("origem", type=Path)
    cli.add_argument("destino", type=Path)
    args = cli.parse_args()
    preparar(args.origem, args.destino,
             Path(__file__).resolve().parents[1] / "hub/nexoflow_hub/nomes_clientes.py")
