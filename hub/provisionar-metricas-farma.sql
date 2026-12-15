-- Executar no banco comercial nexoflow_datastudio pelo proprietário das visões.
-- Criar antes o papel dedicado nf_metricas_farma_leitor com LOGIN, NOINHERIT,
-- NOSUPERUSER, NOCREATEDB, NOCREATEROLE, NOREPLICATION, NOBYPASSRLS e limite de
-- duas conexões. Definir a senha em canal privado, fora deste arquivo.
\set ON_ERROR_STOP on
BEGIN;
DO $$
BEGIN
    IF current_database() <> 'nexoflow_datastudio' THEN
        RAISE EXCEPTION 'METRICAS_BANCO_INCORRETO';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_roles
        WHERE rolname = 'nf_metricas_farma_leitor' AND rolcanlogin AND NOT rolsuper
          AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication
          AND NOT rolbypassrls AND NOT rolinherit AND rolconnlimit BETWEEN 1 AND 2
    ) OR EXISTS (
        SELECT 1 FROM pg_auth_members
        WHERE member = 'nf_metricas_farma_leitor'::regrole
    ) THEN
        RAISE EXCEPTION 'METRICAS_PAPEL_LEITOR_INVALIDO';
    END IF;
END $$;

CREATE OR REPLACE VIEW farma.ds_metricas_publicacao WITH (security_barrier = true) AS
SELECT p.execucao AS revisao, p.versao
FROM controle.nf_publicacoes p
JOIN controle.nf_execucoes e
  ON e.id = p.execucao AND e.versao = p.versao AND e.segmento = p.segmento
WHERE p.segmento = 'FARMA' AND p.versao > 0 AND e.estado = 'READY';

GRANT CONNECT ON DATABASE nexoflow_datastudio TO nf_metricas_farma_leitor;
GRANT USAGE ON SCHEMA farma TO nf_metricas_farma_leitor;
GRANT SELECT ON farma.ds_metricas_publicacao TO nf_metricas_farma_leitor;
GRANT SELECT (data, pedidos, faturamento_produtos, faturamento_frete, faturamento_total)
    ON farma.ds_bi_vendas TO nf_metricas_farma_leitor;
GRANT SELECT (data, produto_codigo, produto_nome, quantidade, receita_item)
    ON farma.ds_bi_itens TO nf_metricas_farma_leitor;
DO $$
BEGIN
    IF to_regprocedure('farma.ds_veiculacao_meta_v4(date,date,boolean)') IS NOT NULL THEN
        GRANT EXECUTE ON FUNCTION farma.ds_veiculacao_meta_v4(date,date,boolean) TO nf_metricas_farma_leitor;
    END IF;
    IF to_regprocedure('farma.ds_atribuicao_periodo_v2(date,date,boolean)') IS NOT NULL THEN
        GRANT EXECUTE ON FUNCTION farma.ds_atribuicao_periodo_v2(date,date,boolean) TO nf_metricas_farma_leitor;
    END IF;
    IF to_regprocedure('farma.ds_aquisicao_historica_v1(date,date,boolean)') IS NOT NULL THEN
        GRANT EXECUTE ON FUNCTION
            farma.ds_aquisicao_historica_v1(date,date,boolean) TO nf_metricas_farma_leitor;
    END IF;
END $$;
-- O leitor só recebe a projeção sanitizada. O produtor privado valida os
-- pedidos na revisão inteira antes de filtrar o ID solicitado no painel.
CREATE OR REPLACE FUNCTION farma.ds_metricas_pedidos_anuncios_v3(
    inicio date, fim date, tipo text, identificador text
)
RETURNS TABLE(anuncio text, campanha text, presente boolean, completa boolean,
    clique date, conversa date, emissao date, vinculo text, receita numeric)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $sql$
BEGIN
    IF inicio IS NULL OR fim IS NULL OR fim - inicio NOT BETWEEN 0 AND 365
       OR identificador IS NULL OR identificador !~ '^[0-9]{1,25}$'
       OR identificador !~ '[1-9]'
       OR tipo IS NULL OR tipo NOT IN ('campanha','grupo','anuncio')
       OR to_regprocedure('farma.ds_atribuicao_linhas_v2(date,date)') IS NULL THEN
        RETURN;
    END IF;
    RETURN QUERY
    WITH catalogo AS (
        SELECT registro->>'conta_id' AS conta, registro->>'anuncio_id' AS ad,
               registro->>'moeda' AS moeda, registro->>'fuso' AS fuso,
               registro->>'politica_atribuicao' AS politica,
               nullif(registro->>'campanha_nome','') AS nome,
               CASE tipo WHEN 'campanha' THEN registro->>'campanha_id'
                         WHEN 'grupo' THEN registro->>'conjunto_id'
                         ELSE registro->>'anuncio_id' END AS codigo
        FROM farma.nf_atuais
        WHERE tabela='Meta_Ads_Diario'
          AND registro->>'segmento'='FARMA' AND registro->>'classificacao'='FARMA'
          AND registro->>'data' BETWEEN to_char(inicio,'YYYY-MM-DD') AND to_char(fim,'YYYY-MM-DD')
    ), alvos AS (
        -- Uma campanha/conjunto divergente não autoriza repetir a mesma venda.
        SELECT conta,ad,moeda,fuso,politica,max(nome) AS nome,
               -- Sem anúncio identificável, a linha impede cobertura integral
               -- mesmo em pesquisas por grupo ou campanha. Mantenha as vendas
               -- dos outros anúncios sem expor o vínculo inválido.
               CASE WHEN ad ~ '^[0-9]{1,25}$' AND ad ~ '[1-9]'
                    AND count(DISTINCT codigo)=1
                    AND bool_and(coalesce(codigo ~ '^[0-9]{1,25}$' AND codigo ~ '[1-9]',false))
                    THEN min(codigo) END AS codigo
        FROM catalogo GROUP BY 1,2,3,4,5
    ), base AS MATERIALIZED (
        SELECT * FROM farma.ds_atribuicao_linhas_v2(inicio,fim)
    ), classificados AS (
        SELECT a.*, b.pedido, b.presente, b.completa,
               bool_and(a.codigo IS NOT NULL) OVER (
                   PARTITION BY b.conta_id,b.moeda,b.fuso,b.politica_atribuicao
               ) AS catalogo_integro
        FROM base b LEFT JOIN alvos a
          ON (b.conta_id,b.moeda,b.fuso,b.politica_atribuicao,b.anuncio_id)
           = (a.conta,a.moeda,a.fuso,a.politica,a.ad)
    ), resultados AS (
        SELECT c.*,
               bool_or(c.presente) OVER () AS ha_evidencia,
               bool_and(c.catalogo_integro AND c.completa AND
                  (c.pedido IS NULL OR c.pedido->>'comprador' IS NOT NULL)) OVER () AS integral,
               count(c.pedido) OVER () AS quantidade
        FROM classificados c WHERE c.codigo=identificador
    )
    SELECT r.ad, r.nome, r.ha_evidencia, r.integral,
           (r.pedido->>'clique')::date, (r.pedido->>'abertura')::date,
           (r.pedido->>'emissao')::date, r.pedido->>'vinculo', (r.pedido->>'receita')::numeric
    FROM resultados r
    WHERE r.pedido IS NOT NULL OR r.quantidade=0
    ORDER BY r.pedido->>'emissao' DESC NULLS LAST, r.ad, r.conta, r.moeda, r.fuso, r.politica,
             r.pedido->>'pedido'
    LIMIT 101;
END
$sql$;
REVOKE ALL ON FUNCTION farma.ds_metricas_pedidos_anuncios_v3(date,date,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION farma.ds_metricas_pedidos_anuncios_v3(date,date,text,text)
    TO nf_metricas_farma_leitor;
-- Consumidores v2 também passam pela mesma conferência, sem duplicar regras.
CREATE OR REPLACE FUNCTION farma.ds_metricas_pedidos_anuncios_v2(
    inicio date, fim date, tipo text, identificador text
)
RETURNS TABLE(anuncio text, campanha text, presente boolean, completa boolean,
    clique date, conversa date, emissao date, vinculo text, receita numeric)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $sql$
    SELECT * FROM farma.ds_metricas_pedidos_anuncios_v3(inicio,fim,tipo,identificador)
$sql$;
REVOKE ALL ON FUNCTION farma.ds_metricas_pedidos_anuncios_v2(date,date,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION farma.ds_metricas_pedidos_anuncios_v2(date,date,text,text)
    TO nf_metricas_farma_leitor;
ALTER ROLE nf_metricas_farma_leitor IN DATABASE nexoflow_datastudio
    SET default_transaction_read_only = on;
COMMIT;
