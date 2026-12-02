-- Executar como proprietário das visões após provisionar o papel privado de leitura.
\set ON_ERROR_STOP on
BEGIN;
DO $$ BEGIN
 IF current_database() NOT IN ('nexoflow_datastudio','nexoflow_datastudio_homologacao')
 OR NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='nf_fontes_farma_leitor' AND rolcanlogin
 AND NOT rolsuper AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication AND NOT rolbypassrls)
 OR EXISTS(SELECT 1 FROM pg_auth_members WHERE member='nf_fontes_farma_leitor'::regrole)
 THEN RAISE EXCEPTION 'DESTINO_OU_PAPEL_DE_FONTES_INVALIDO'; END IF;
 EXECUTE format('GRANT CONNECT ON DATABASE %I TO nf_fontes_farma_leitor', current_database());
END $$;
GRANT USAGE ON SCHEMA farma TO nf_fontes_farma_leitor;
CREATE OR REPLACE VIEW farma.ds_fontes_ready WITH(security_barrier=true) AS
 SELECT p.execucao AS revisao,p.versao,e.confirmado,e.recibo FROM controle.nf_publicacoes p
 JOIN controle.nf_execucoes e ON e.id=p.execucao AND e.versao=p.versao AND e.segmento=p.segmento
 WHERE p.segmento='FARMA' AND e.estado='READY';
GRANT SELECT ON farma.ds_fontes_ready TO nf_fontes_farma_leitor;

CREATE OR REPLACE VIEW farma.ds_fontes_midia WITH(security_barrier=true) AS
 SELECT registro->>'conta_id' AS conta_id,
        registro->>'moeda' AS moeda,
        registro->>'fuso' AS fuso,
        registro->>'politica_atribuicao' AS politica_atribuicao,
        registro->>'classificacao' AS classificacao,
        registro->>'segmento' AS segmento,
        registro->>'data' AS data,
        registro->>'anuncio_id' AS anuncio_id,
        registro->>'conversas_iniciadas_meta' AS conversas_iniciadas_meta,
        registro->>'investimento_atribuivel' AS investimento_atribuivel
 FROM farma.nf_atuais WHERE tabela='BI_Meta_Resultados' AND registro->>'segmento'='FARMA' AND registro->>'classificacao'='FARMA';
GRANT SELECT ON farma.ds_fontes_midia TO nf_fontes_farma_leitor;

CREATE OR REPLACE VIEW farma.ds_fontes_contatos WITH(security_barrier=true) AS
 SELECT registro->>'contact_uuid' AS contact_uuid,
        registro->>'farmalider_cliente_id' AS farmalider_cliente_id,
        registro->>'farmalider_cliente_status' AS farmalider_cliente_status,
        coalesce(nullif(registro->>'contact_urn_whatsapp',''),registro->>'contact_urn') AS urn
 FROM farma.nf_atuais WHERE tabela='Base_Contatos';
GRANT SELECT ON farma.ds_fontes_contatos TO nf_fontes_farma_leitor;

CREATE OR REPLACE VIEW farma.ds_fontes_pedidos WITH(security_barrier=true) AS
 SELECT registro->>'segmento' AS segmento,
        registro->>'pedido_id' AS pedido_id,
        registro->>'cliente_id' AS cliente_id,
        registro->>'contato_weni' AS contato_weni,
        registro->>'data' AS data,
        registro->>'estado' AS estado,
        registro->>'vigente' AS vigente,
        registro->>'faturamento' AS faturamento
 FROM farma.nf_atuais WHERE tabela='Historico_Pedidos' AND registro->>'segmento'='FARMA' AND registro->>'vigente'='Sim';
GRANT SELECT ON farma.ds_fontes_pedidos TO nf_fontes_farma_leitor;

CREATE OR REPLACE VIEW farma.ds_fontes_emissoes WITH(security_barrier=true) AS
 SELECT registro->>'segment' AS segment,
        registro->>'id' AS id,
        registro->>'owner' AS owner,
        jsonb_build_object('segment', (registro->>'record')::jsonb->'segment', 'id', (registro->>'record')::jsonb->'id', 'owner', (registro->>'record')::jsonb->'owner', 'date', (registro->>'record')::jsonb->'date', 'state', (registro->>'record')::jsonb->'state', 'revenue_cents', (registro->>'record')::jsonb->'revenue_cents')::text AS record
 FROM farma.nf_atuais WHERE tabela='Cache_history_orders' AND registro->>'segment'='FARMA';
GRANT SELECT ON farma.ds_fontes_emissoes TO nf_fontes_farma_leitor;

CREATE OR REPLACE VIEW farma.ds_fontes_vinculos WITH(security_barrier=true) AS
 SELECT registro->>'pedido_chave' AS pedido_chave,
        registro->>'pedido_id' AS pedido_id,
        registro->>'origem_pedido' AS origem_pedido,
        registro->>'status_confirmacao' AS status_confirmacao,
        registro->>'data_hora' AS data_hora,
        registro->>'contact_uuid' AS contact_uuid,
        registro->>'cpf_normalizado' AS cpf_normalizado,
        registro->>'farmalider_cliente_id' AS farmalider_cliente_id,
        registro->>'farmalider_emissao' AS farmalider_emissao,
        registro->>'farmalider_cod_cliente' AS farmalider_cod_cliente,
        registro->>'farmalider_status_pedido' AS farmalider_status_pedido,
        registro->>'farmalider_cancelamento' AS farmalider_cancelamento,
        registro->>'status_validacao' AS status_validacao,
        registro->>'farmalider_forma_pagamento' AS farmalider_forma_pagamento,
        registro->>'farmalider_status_pedido_nome' AS farmalider_status_pedido_nome
 FROM farma.nf_atuais WHERE tabela='Pedidos_FarmaLider';
GRANT SELECT ON farma.ds_fontes_vinculos TO nf_fontes_farma_leitor;

CREATE OR REPLACE VIEW farma.ds_fontes_cobertura WITH(security_barrier=true) AS
 SELECT registro->>'segmento' AS segmento,
        registro->>'inicio' AS inicio,
        registro->>'fim' AS fim,
        registro->>'vigente' AS vigente,
        registro->>'extracao' AS extracao,
        registro->>'pendencias' AS pendencias,
        registro->>'atualizado' AS atualizado
 FROM farma.nf_atuais WHERE tabela='BI_Cobertura_Historica' AND registro->>'segmento'='FARMA';
GRANT SELECT ON farma.ds_fontes_cobertura TO nf_fontes_farma_leitor;
CREATE OR REPLACE VIEW farma.ds_fontes_pacotes WITH(security_barrier=true) AS
 SELECT registro->>'conta_id' AS conta, registro->>'anuncio_id' AS ad, registro->>'moeda' AS moeda,
 registro->>'fuso' AS fuso, registro->>'politica_atribuicao' AS politica, registro->>'data' AS dia,
 nullif(registro->>'payload_api_json','')::jsonb->'nf_pedidos_periodo_v1' AS evidencia
 FROM farma.nf_atuais WHERE tabela='Meta_Ads_Diario' AND registro->>'segmento'='FARMA'
 AND registro->>'classificacao'='FARMA';
GRANT SELECT ON farma.ds_fontes_pacotes TO nf_fontes_farma_leitor;
COMMIT;
