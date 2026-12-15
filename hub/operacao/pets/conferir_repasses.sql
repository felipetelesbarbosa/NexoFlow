-- Executar com o leitor do ambiente, em transação somente leitura.
-- Parâmetros posicionais PostgreSQL via psycopg: ambiente, Noturno, sucessor.
WITH alvo AS (
    SELECT %s::text AS ambiente, %s::text AS noturno, %s::text AS sucessor
), origem AS (
    SELECT r.resultado AS doc, a.*
    FROM pet_coleta.recibos r CROSS JOIN alvo a
    WHERE rotina='noturno' AND execucao=a.noturno
      AND resultado->>'segmento'='PET' AND resultado->>'ambiente'=a.ambiente
      AND resultado->>'execucao'=a.noturno AND resultado->>'rotina'='noturno'
      AND jsonb_typeof(resultado#>'{fila,encaminhadas}')='array'
), enviados AS (
    SELECT item, o.noturno, o.sucessor
    FROM origem o CROSS JOIN LATERAL jsonb_array_elements(o.doc#>'{fila,encaminhadas}') item
), leituras AS (
    SELECT r.execucao, r.resultado AS doc
    FROM pet_coleta.recibos r CROSS JOIN origem o
    WHERE r.rotina='incremental' AND resultado->>'segmento'='PET'
      AND resultado->>'ambiente'=o.ambiente AND resultado->>'rotina'='incremental'
      AND resultado->>'execucao'=r.execucao
      AND (resultado->>'leitura')::timestamptz >= (o.doc->>'leitura')::timestamptz
), recebidos AS (
    SELECT execucao, item FROM leituras CROSS JOIN LATERAL jsonb_array_elements(
        CASE WHEN jsonb_typeof(doc#>'{fila,recebidas_do_noturno}')='array'
             THEN doc#>'{fila,recebidas_do_noturno}' ELSE '[]'::jsonb END
    ) item
), cruzamento AS (
    SELECT e.item, e.sucessor, count(r.item) AS vezes,
           count(*) FILTER (WHERE r.execucao=e.sucessor) AS imediato,
           count(*) FILTER (WHERE nullif(e.item->>'geracao','')=r.item->>'geracao') AS geracao
    FROM enviados e LEFT JOIN recebidos r
      ON r.item->>'noturno'=e.noturno AND e.item->>'noturno'=e.noturno
      AND nullif(e.item->>'id','')=r.item->>'id' AND nullif(e.item->>'dia','')=r.item->>'dia'
    GROUP BY e.item, e.sucessor
)
SELECT EXISTS(SELECT FROM origem) AS origem_valida,
       EXISTS(SELECT FROM leituras, alvo WHERE execucao=sucessor) AS sucessor_presente,
       (SELECT count(*) FROM leituras WHERE jsonb_typeof(doc#>'{fila,recebidas_do_noturno}') IS DISTINCT FROM 'array') AS listas_ausentes,
       (SELECT count(*) FROM enviados) AS enviados,
       (SELECT count(DISTINCT item->>'id') FROM enviados) AS ids_distintos,
       count(*) FILTER (WHERE vezes=1 AND imediato=1) AS unicos_no_sucessor,
       count(*) FILTER (WHERE vezes=1 AND imediato=0) AS unicos_posteriores,
       count(*) FILTER (WHERE vezes>1) AS repetidos,
       count(*) FILTER (WHERE vezes=0) AS sem_correspondencia,
       count(*) FILTER (WHERE vezes=1 AND geracao=1) AS geracoes_coincidentes
FROM cruzamento;
