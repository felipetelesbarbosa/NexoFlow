-- psql -XqAt -v ON_ERROR_STOP=1 -v inicio=AAAA-MM-DD -v fim=AAAA-MM-DD
-- -v conta=ID -v revisao=UUID -v manifesto=SHA256 -f este-arquivo
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL statement_timeout = '30s';
DO $$ BEGIN
    IF current_database() <> 'nexoflow_datastudio_homologacao' THEN
        RAISE EXCEPTION 'Banco de homologação obrigatório';
    END IF;
END $$;
SELECT jsonb_build_object(
    'fonte','farma.ds_destino_meta_base_v1','ambiente','homologacao',
    'inicio',:'inicio'::date,'fim',:'fim'::date,'conta',:'conta',
    'recibo',jsonb_build_object('state',e.recibo->'state','version',e.recibo->'version',
        'revision',e.recibo->'revision','manifest_hash',e.recibo->'manifest_hash'),
    'linhas',(SELECT coalesce(jsonb_agg(to_jsonb(f) ORDER BY f.anuncio_id,f.data),'[]')
        FROM (SELECT data,conta_id,anuncio_id,segmento,classificacao,moeda,fuso,politica_atribuicao,
                     impressoes::text,investimento_original::text,conversas_iniciadas_meta::text
              FROM farma.ds_destino_meta_base_v1
              WHERE conta_id=:'conta' AND data BETWEEN :'inicio'::date AND :'fim'::date) f)) AS referencia_meta
FROM controle.nf_publicacoes p JOIN controle.nf_execucoes e ON p.execucao=e.id
WHERE p.segmento=e.segmento AND p.segmento='FARMA' AND p.versao=e.versao
  AND p.execucao=:'revisao'::uuid AND e.estado='READY'
  AND e.recibo->>'manifest_hash'=:'manifesto'
\gset
\echo :referencia_meta
ROLLBACK;
