-- Instalar no banco do receptor HML. O leitor de pedidos entrega a projeção
-- da READY em hub.pedidos_farma_confirmados_para_conciliar, inclusive pedidos
-- sem ticket comprovado. O papel instalador precisa apenas de leitura na origem.
BEGIN;
DO $$
BEGIN
    IF current_database() !~ '^nexoflow_hub_hml(_[a-z0-9]+)?$' THEN
        RAISE EXCEPTION 'DESTINO_HML_OBRIGATORIO';
    END IF;
    IF (SELECT count(*) FROM information_schema.columns
        WHERE table_schema='hub' AND table_name='pedidos_farma_confirmados_para_conciliar'
          AND (column_name,udt_name) IN (('revisao','uuid'),('pedido_chave','text'),
              ('emissao','timestamptz'),('ticket_uuid','uuid'))) <> 4 THEN
        RAISE EXCEPTION 'CONFERIR_PROJECAO_HML_DE_PEDIDOS_CONFIRMADOS';
    END IF;
END $$;

CREATE OR REPLACE VIEW hub.conciliacao_transferencias_farma
WITH (security_invoker = true) AS
WITH pedidos AS (
    SELECT revisao, pedido_chave, min(emissao) AS emissao,
           (array_agg(DISTINCT ticket_uuid) FILTER (WHERE ticket_uuid IS NOT NULL))[1] AS ticket,
           (count(DISTINCT emissao) <> 1 OR count(emissao) <> count(*)
             OR count(DISTINCT ticket_uuid) > 1) AS divergente
    FROM hub.pedidos_farma_confirmados_para_conciliar
    GROUP BY revisao, pedido_chave
)
SELECT p.revisao, p.pedido_chave, p.emissao, e.ocorrido_em AS transferencia,
       CASE WHEN p.divergente THEN 'Evidência divergente'
            WHEN p.ticket IS NULL THEN 'Vínculo com atendimento pendente'
            WHEN e.recibo IS NULL THEN 'Aguardando transferência'
            WHEN p.emissao < e.ocorrido_em THEN 'Pedido anterior à transferência'
            ELSE 'Conciliado' END AS situacao
FROM pedidos p
LEFT JOIN hub.eventos_weni e ON e.segmento = 'FARMA'
    AND e.tipo = 'atendimento_transferido' AND e.evento_id = p.ticket AND NOT p.divergente;
COMMIT;
