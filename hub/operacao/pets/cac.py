"""Porte PET para homologação. As fontes privadas são mapeadas pelo chamador."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from psycopg import sql
from psycopg.rows import dict_row

JANELA = timedelta(hours=168)


def dentro_da_janela(clique: datetime, abertura: datetime, emissao: datetime) -> bool:
    """Guarda do produtor após a confirmação do vínculo oficial com o pedido."""
    for instante in (clique, abertura, emissao):
        if not isinstance(instante, datetime) or instante.utcoffset() is None:
            return False
    inicio = clique.astimezone(UTC)
    fim = emissao.astimezone(UTC)
    return inicio <= abertura.astimezone(UTC) <= fim and fim - inicio <= JANELA


def _janela_sql(clique, abertura, emissao):
    # IS TRUE também bloqueia NULL na restrição, onde UNKNOWN passaria.
    return sql.SQL("""(
        pg_typeof({c}) = 'timestamptz'::regtype AND
        pg_typeof({a}) = 'timestamptz'::regtype AND
        pg_typeof({e}) = 'timestamptz'::regtype AND
        isfinite({c}) AND isfinite({a}) AND isfinite({e}) AND
        {c} <= {a} AND {e} BETWEEN {a} AND {c} + interval '168 hours'
    ) IS TRUE""").format(
        c=sql.Identifier(clique), a=sql.Identifier(abertura), e=sql.Identifier(emissao)
    )


def restricao_sql(esquema: str, *, clique: str, abertura: str, emissao: str):
    """Gera somente o DDL aditivo. Não substitui restrições, nem altera dados antigos."""
    if len({clique, abertura, emissao}) != 3:
        raise ValueError("Mapeie três colunas distintas.")
    return sql.SQL("""
        ALTER TABLE {} ADD CONSTRAINT pet_clique_168h CHECK ({}) NOT VALID
    """).format(
        sql.Identifier(esquema, "meta_atribuicoes"),
        _janela_sql(clique, abertura, emissao),
    )


@dataclass(frozen=True)
class FontesPet:
    """SELECTs internos, nunca recebidos do usuário. Ver CAC.md para os aliases."""

    recibo: sql.Composable
    midia: sql.Composable
    pedidos: sql.Composable


# Um SELECT fixa o mesmo snapshot para a cobertura, os totais e os detalhes.
# O pedido é reconciliado na revisão inteira antes de restringir por clique ou ID.
_LEITURA = sql.SQL("""
WITH recibo AS ({recibo}), midia AS ({midia}), pedidos AS ({pedidos}),
corte AS (
    SELECT * FROM recibo
    WHERE segmento = 'PET' AND inicio = %(inicio)s AND fim = %(fim)s
), atual AS (
    SELECT * FROM corte
    WHERE (SELECT count(*) FROM corte) = 1
      AND revisao = %(revisao)s AND geracao = %(geracao)s
), veiculacao AS (
    SELECT DISTINCT m.anuncio, m.campanha, m.conjunto, m.investimento_centavos
    FROM midia m JOIN atual USING (segmento, revisao, geracao, inicio, fim)
), catalogo AS (
    SELECT m.*,
           (m.anuncio ~ '^[0-9]{{1,25}}$'
            AND count(*) OVER (PARTITION BY m.anuncio) = 1) IS TRUE AS identificavel,
           CASE %(nivel)s::text WHEN 'campanha' THEN m.campanha
                WHEN 'conjunto' THEN m.conjunto ELSE m.anuncio END AS codigo
    FROM veiculacao m
), unicos AS (
    SELECT DISTINCT p.pedido, p.anuncio, p.comprador, p.clique, p.abertura,
                    p.emissao, p.receita_centavos, p.confirmado
    FROM pedidos p JOIN atual USING (segmento, revisao, geracao)
), conferidos AS (
    SELECT *, count(*) OVER (PARTITION BY pedido) AS versoes FROM unicos
), validos AS (
    SELECT p.*, m.codigo
    FROM conferidos p JOIN catalogo m USING (anuncio) CROSS JOIN atual r
    WHERE p.versoes = 1 AND btrim(p.pedido) <> '' AND p.confirmado
      AND m.identificavel AND p.receita_centavos >= 0
      AND p.clique >= r.inicio AND p.clique < r.fim
      AND {janela} AND p.emissao <= r.coletado_em
), prova AS (
    SELECT r.revisao, r.geracao, (
        r.completa AND pg_typeof(r.coletado_em) = 'timestamptz'::regtype AND isfinite(r.coletado_em)
        AND r.coletado_em >= r.fim + interval '168 hours'
        AND r.qtd_anuncios = (SELECT count(*) FROM catalogo)
        AND r.qtd_pedidos = (SELECT count(*) FROM validos)
        AND r.qtd_pedidos = (
            SELECT count(*) FROM conferidos
            WHERE isfinite(clique) IS NOT TRUE OR (clique >= r.inicio AND clique < r.fim)
        )
        AND NOT EXISTS (
            SELECT FROM pedidos p WHERE p.segmento = r.segmento AND p.revisao = r.revisao
              AND p.geracao IS DISTINCT FROM r.geracao
        )
        AND NOT EXISTS (
            SELECT FROM midia m WHERE m.segmento = r.segmento AND m.revisao = r.revisao
              AND m.inicio = r.inicio AND m.fim = r.fim AND m.geracao IS DISTINCT FROM r.geracao
        )
        AND NOT EXISTS (
            SELECT FROM catalogo WHERE NOT identificavel
               OR (codigo ~ '^[0-9]{{1,25}}$') IS NOT TRUE
               OR (investimento_centavos >= 0) IS NOT TRUE
        )
    ) IS TRUE AS integral
    FROM atual r
), verba AS (
    SELECT CASE WHEN count(*) = count(DISTINCT anuncio) + count(*) FILTER (WHERE anuncio IS NULL)
                THEN sum(investimento_centavos) FILTER (WHERE investimento_centavos >= 0)
           END AS custo
    FROM catalogo WHERE %(codigo)s::text IS NULL OR codigo = %(codigo)s
), vendas AS (
    SELECT * FROM validos WHERE %(codigo)s::text IS NULL OR codigo = %(codigo)s
), totais AS (
    SELECT count(*) AS n, sum(receita_centavos) AS receita,
           CASE WHEN count(nullif(btrim(comprador), '')) = count(*)
                THEN count(DISTINCT comprador) END AS pessoas
    FROM vendas
)
SELECT revisao, geracao, integral AND pessoas IS NOT NULL AND custo IS NOT NULL AS completa,
       custo AS investimento_centavos,
       CASE WHEN n > 0 OR integral THEN n END AS pedidos,
       CASE WHEN n > 0 OR integral THEN pessoas END AS compradores,
       CASE WHEN n > 0 OR integral THEN coalesce(receita, 0) END AS receita_centavos,
       round(custo / (100.0 * nullif(pessoas, 0)), 2) AS cac,
       round(custo / (100.0 * nullif(n, 0)), 2) AS cpa,
       CASE WHEN n > 0 OR integral THEN round(coalesce(receita, 0)::numeric / nullif(custo, 0), 2)
            END AS roas,
       n > 100 AS truncado,
       ARRAY(
           SELECT jsonb_build_object('anuncio', anuncio, 'clique', clique,
                     'abertura', abertura, 'emissao', emissao, 'receita_centavos', receita_centavos)
           FROM vendas ORDER BY emissao DESC, anuncio, pedido LIMIT 100
       ) AS compras
FROM prova CROSS JOIN verba CROSS JOIN totais
""")


def consultar(
    db,
    fontes: FontesPet,
    *,
    revisao: str,
    geracao: str,
    inicio: datetime,
    fim: datetime,
    nivel: str | None = None,
    codigo: str | None = None,
):
    """Cartão ou pesquisa no intervalo de cliques [inicio, fim) no fuso da conta."""
    if not revisao.strip() or not geracao.strip():
        raise ValueError("Informe a revisão e a geração do PET.")
    if (
        inicio.utcoffset() is None
        or fim.utcoffset() is None
        or inicio.astimezone(UTC) >= fim.astimezone(UTC)
    ):
        raise ValueError("Intervalo inválido ou sem fuso.")
    if nivel == "grupo":  # Valor usado para o conjunto na pesquisa do Métricas.
        nivel = "conjunto"
    if (nivel, codigo) != (None, None) and (
        nivel not in ("campanha", "conjunto", "anuncio")
        or not re.fullmatch(r"[0-9]{1,25}", codigo or "")
    ):
        raise ValueError("Filtro de pesquisa inválido.")
    consulta = _LEITURA.format(
        recibo=fontes.recibo,
        midia=fontes.midia,
        pedidos=fontes.pedidos,
        janela=_janela_sql("clique", "abertura", "emissao"),
    )
    with db.cursor(row_factory=dict_row) as cursor:
        cursor.execute(
            consulta,
            dict(
                revisao=revisao,
                geracao=geracao,
                inicio=inicio,
                fim=fim,
                nivel=nivel,
                codigo=codigo,
            ),
        )
        resultado = cursor.fetchone()
    if resultado is None:
        raise ValueError("Revisão PET ausente, ambígua ou substituída.")
    return resultado
