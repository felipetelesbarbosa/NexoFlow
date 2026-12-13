"""Fontes adicionais do leitor de homologação. Compartilham a população e a revisão."""

DIM = "data conta_id moeda fuso politica_atribuicao".split()
METRICS = {
    "anuncios": "Anúncios distintos com entrega no período",
    "investimento_original": "Investimento original da conta na moeda do fato",
    "investimento_comprovado": "Investimento com destino exclusivo FARMA em todo o grupo",
    "pedidos_confirmados": "Pedidos únicos atribuídos pela rotina nativa",
    "receita_confirmada": "Receita dos pedidos atribuídos em BRL",
    "eventos_ctwa": "Eventos CTWA deduplicados no projeto",
    "wa_1": "Eventos com vigência comprovada do primeiro número",
    "wa_2": "Eventos com vigência comprovada do segundo número",
    "pendentes": "Eventos sem receptor comprovado",
    "conversas_meta": "Conversas iniciadas segundo a Meta",
    "conversas_meta_informadas": "Subtotal das conversas Meta nos fatos que informam a métrica",
    "fatos_sem_metrica_meta": "Fatos diários de anúncios sem valor para conversas Meta",
    "conversas_weni": "Conversas Weni distintas no grupo com identidade e cobertura completas",
    "dias_parciais": "Fatos diários com cobertura parcial ou desconhecida",
    "cpa": "Custo exclusivo dividido pelos pedidos do intervalo",
    "roas": "Receita em BRL dividida pelo investimento exclusivo em BRL",
}
COMMERCIAL_METRICS = {
    "pedidos_conversa_anuncio": "Pedidos na conversa do anúncio",
    "receita_conversa_anuncio": "Receita na conversa do anúncio",
    "pedidos_apos_conversa_7d": "Pedidos após a conversa do anúncio (até 7 dias)",
    "receita_apos_conversa_7d": "Receita após a conversa do anúncio (até 7 dias)",
    "novos_clientes_anuncio": "Novos clientes na conversa do anúncio",
    "cac_novos_clientes": "CAC de novos clientes",
    "cpa_conversa_anuncio": "CPA na conversa do anúncio",
    "roas_conversa_anuncio": "ROAS na conversa do anúncio",
    "dias_comerciais_parciais": "Fatos diários com atribuição comercial parcial",
}
METRICS.update(COMMERCIAL_METRICS)
PERIOD_METRICS = {
    "pedidos_atribuidos_periodo": "Pedidos atribuídos no período",
    "receita_atribuida_periodo": "Receita atribuída no período",
    "primeiros_clientes_periodo": "Clientes com primeira compra atribuída no período",
    "cpa_periodo": "Custo por venda",
    "roas_periodo": "Retorno sobre anúncios",
    "cac_periodo": "Custo por comprador distinto atribuído no período",
    "clientes_atribuidos_no_periodo": "Compradores distintos atribuídos no período",
}
PERIOD_STATES = {
    "status_cpa_periodo": "Situação do custo por venda",
    "status_roas_periodo": "Situação do retorno sobre anúncios",
    "status_cac_periodo": "Situação do custo por cliente",
}
METRICS.update(PERIOD_METRICS)
PERIOD = ("Anuncios_Veiculados_FARMA", "Resumo_Anuncios_Veiculados_FARMA")
DETAIL = "Destinos_CTWA_Diarios"
CATALOG = "Catalogo_Destinos_Meta"

# A mesma conta pode ter mais de um fato sem anúncio identificável no dia.
# Chaves técnicas distintas não comprovam veiculações distintas. Conserve a
# presença desses fatos, mas não some seus valores nem lhes atribua um ID.
_MEDIA_FACTS = """
      fatos AS (
        SELECT b.*, b.impressoes>0 OR b.investimento_original>0 AS entregue,
          CASE WHEN b.anuncio_id ~ '^[0-9]{1,25}$' AND b.anuncio_id ~ '[1-9]'
            THEN b.anuncio_id END AS id_valido
        FROM farma.ds_destino_meta_base_v1 b WHERE b.data BETWEEN inicio AND fim
      ), veiculacao AS MATERIALIZED (
        SELECT f.*,
          CASE WHEN f.id_valido IS NULL THEN f.entregue ELSE
            bool_or(f.entregue) OVER(PARTITION BY f.conta_id,f.id_valido) END AS veiculado,
          f.id_valido IS NULL AND count(*) OVER(PARTITION BY f.conta_id,f.data,f.id_valido)>1 AS ambiguo
        FROM fatos f
      )"""


def specs():
    for name in PERIOD:
        fields = [
            *DIM,
            *([] if name == PERIOD[1] else ["anuncio_id", "campanha_nome"]),
            *METRICS,
            *PERIOD_STATES,
        ]
        yield name, fields, "data"
    yield (
        DETAIL,
        [
            *DIM,
            "anuncio_id",
            "destino",
            "situacao",
            "configurado",
            "cobertura",
            "eventos_ctwa",
        ],
        "data",
    )
    yield CATALOG, ["campo", "definicao", "origem", "grao", "agregacao", "nulos"], None


def install(conn):
    conn.execute("""CREATE OR REPLACE VIEW farma.ds_destino_meta_base_v1 WITH(security_barrier=true) AS
      SELECT b.*, p.payload->'nf_destino_v1' AS audit,
        nullif(btrim(d.registro->>'campanha_nome'),'') AS campanha_nome,
        p.payload->'nf_atribuicao_comercial_v1' AS atrib_comercial
      FROM farma.ds_bi_meta_resultados b LEFT JOIN farma.nf_atuais d ON
      d.tabela='Meta_Ads_Diario' AND d.registro->>'chave'=b.chave
      CROSS JOIN LATERAL (SELECT CASE WHEN pg_input_is_valid(d.registro->>'payload_api_json','jsonb')
        THEN (d.registro->>'payload_api_json')::jsonb END payload) p
      WHERE b.segmento='FARMA' AND b.classificacao='FARMA'""")
    conn.execute("""CREATE OR REPLACE VIEW farma.ds_destinos_ctwa_diarios WITH(security_barrier=true) AS
      SELECT b.data,b.conta_id,b.moeda,b.fuso,b.politica_atribuicao,b.anuncio_id,
        CASE WHEN e.key IN ('WA_1','WA_2') THEN e.key ELSE 'PENDENTE' END AS destino,
        e.key AS situacao,coalesce(b.audit->>'configurado','SEM_AUDITORIA') AS configurado,
        coalesce(b.audit->>'cobertura','DESCONHECIDA') AS cobertura,e.value::numeric AS eventos_ctwa
      FROM farma.ds_destino_meta_base_v1 b CROSS JOIN LATERAL jsonb_each_text(
        coalesce(nullif(b.audit->'eventos','{}'::jsonb),
          jsonb_build_object(CASE WHEN b.audit IS NULL THEN 'SEM_AUDITORIA' ELSE 'SEM_EVENTOS' END,b.eventos_ctwa))) e""")
    conn.execute("""CREATE OR REPLACE FUNCTION farma.ds_veiculacao_meta_v3(inicio date,fim date,resumo boolean)
    RETURNS TABLE(data date,conta_id text,moeda text,fuso text,politica_atribuicao text,anuncio_id text,
      anuncios bigint,investimento_original numeric, investimento_comprovado numeric,pedidos_confirmados numeric,
      receita_confirmada numeric,eventos_ctwa numeric,wa_1 numeric,wa_2 numeric,pendentes numeric,
      conversas_meta numeric,conversas_weni bigint,dias_parciais bigint,cpa numeric,roas numeric,
      conversas_meta_informadas numeric,fatos_sem_metrica_meta bigint,campanha_nome text)
    LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $fn$
    BEGIN
      IF inicio IS NULL OR fim IS NULL OR fim<inicio THEN RAISE EXCEPTION 'DS_PERIODO_INVALIDO'; END IF;
      IF EXISTS (SELECT 1 FROM farma.ds_destino_meta_base_v1 x WHERE x.data BETWEEN inicio AND fim
        AND x.anuncio_id ~ '^[0-9]{1,25}$' AND x.anuncio_id ~ '[1-9]'
        GROUP BY x.conta_id,x.anuncio_id,x.data HAVING count(*)>1) THEN
        RAISE EXCEPTION 'DS_ANUNCIOS_GRAO_AMBIGUO'; END IF;
      IF EXISTS (SELECT 1 FROM farma.ds_destino_meta_base_v1 x WHERE x.data BETWEEN inicio AND fim
        AND x.audit IS NOT NULL AND x.eventos_ctwa IS DISTINCT FROM (SELECT coalesce(sum(value::numeric),0)
          FROM jsonb_each_text(x.audit->'eventos'))) THEN RAISE EXCEPTION 'DS_DESTINOS_CONTAGEM_DIVERGENTE'; END IF;
      RETURN QUERY WITH """ + _MEDIA_FACTS + """, escopos AS (
        SELECT b.conta_id,b.moeda,b.fuso,b.politica_atribuicao,CASE WHEN resumo THEN NULL ELSE b.anuncio_id END ad,
          count(*) FILTER(WHERE b.ambiguo) AS ambiguos
        FROM veiculacao b WHERE b.veiculado AND (resumo OR NOT b.ambiguo) GROUP BY 1,2,3,4,5
      ), base AS MATERIALIZED (
        SELECT * FROM veiculacao b WHERE b.veiculado AND NOT b.ambiguo
      ), identidades AS (
        SELECT b.conta_id,b.moeda,b.fuso,b.politica_atribuicao,CASE WHEN resumo THEN NULL ELSE b.anuncio_id END ad,
        count(DISTINCT i.id) n FROM base b CROSS JOIN LATERAL jsonb_array_elements_text(
          CASE WHEN jsonb_typeof(b.audit->'conversas_distintas_privadas')='array'
               THEN b.audit->'conversas_distintas_privadas' ELSE '[]'::jsonb END) i(id)
        GROUP BY 1,2,3,4,5
      ), grupos AS (
        SELECT b.conta_id,b.moeda,b.fuso,b.politica_atribuicao,CASE WHEN resumo THEN NULL ELSE b.anuncio_id END ad,
        count(DISTINCT b.id_valido) n,
        CASE WHEN count(b.investimento_original)=count(*) THEN sum(b.investimento_original) END custo,
        CASE WHEN count(*) FILTER(WHERE b.audit->>'configurado'='FARMA' AND b.investimento_atribuivel IS NOT NULL)=count(*)
          THEN sum(b.investimento_atribuivel) END exclusivo,
        CASE WHEN count(b.pedidos_confirmados)=count(*) THEN sum(b.pedidos_confirmados) END pedidos,
        CASE WHEN count(*) FILTER(WHERE b.moeda_receita='BRL' AND b.receita_confirmada IS NOT NULL)=count(*)
          THEN sum(b.receita_confirmada) END receita,
        CASE WHEN count(b.eventos_ctwa)=count(*) THEN sum(b.eventos_ctwa) END ctwa,
        sum(coalesce((b.audit->'eventos'->>'WA_1')::numeric,0)) wa1,
        sum(coalesce((b.audit->'eventos'->>'WA_2')::numeric,0)) wa2,
        CASE WHEN count(b.conversas_iniciadas_meta)=count(*) THEN sum(b.conversas_iniciadas_meta) END conv,
        sum(b.conversas_iniciadas_meta) conv_informadas,
        count(*)-count(b.conversas_iniciadas_meta) sem_metrica,
        CASE WHEN NOT resumo THEN (array_agg(b.campanha_nome ORDER BY b.data DESC)
          FILTER(WHERE b.campanha_nome IS NOT NULL))[1] END campanha,
        bool_and(coalesce(jsonb_typeof(b.audit->'conversas_distintas_privadas')='array',false)) identidades_completas,
        count(*) FILTER(WHERE b.audit->>'cobertura' IS DISTINCT FROM 'COMPLETA') parciais
        FROM base b GROUP BY 1,2,3,4,5
      ) SELECT inicio,e.conta_id,e.moeda,e.fuso,e.politica_atribuicao,e.ad,coalesce(g.n,0),
        CASE WHEN e.ambiguos=0 THEN g.custo END,g.exclusivo,
        g.pedidos,g.receita,g.ctwa,g.wa1,g.wa2,g.ctwa-g.wa1-g.wa2,
        CASE WHEN e.ambiguos=0 THEN g.conv END,
        CASE WHEN e.ambiguos=0 AND g.identidades_completas THEN coalesce(i.n,0) END,
        coalesce(g.parciais,0)+e.ambiguos,
        CASE WHEN e.ambiguos=0 THEN g.exclusivo/nullif(g.pedidos,0) END,
        CASE WHEN e.ambiguos=0 AND g.moeda='BRL' THEN g.receita/nullif(g.exclusivo,0) END,
        g.conv_informadas,coalesce(g.sem_metrica,0)+e.ambiguos,g.campanha
        FROM escopos e LEFT JOIN grupos g
          ON (e.conta_id,e.moeda,e.fuso,e.politica_atribuicao)=(g.conta_id,g.moeda,g.fuso,g.politica_atribuicao)
          AND e.ad IS NOT DISTINCT FROM g.ad
        LEFT JOIN identidades i ON (i.conta_id,i.moeda,i.fuso,i.politica_atribuicao)=(g.conta_id,g.moeda,g.fuso,g.politica_atribuicao)
          AND i.ad IS NOT DISTINCT FROM g.ad
        ORDER BY e.conta_id,e.moeda,e.fuso,e.politica_atribuicao,e.ad;
    END $fn$""")
    # Preserve a assinatura e a cobertura exigida pelos leitores anteriores.
    conn.execute("""CREATE OR REPLACE FUNCTION farma.ds_veiculacao_meta_v1(inicio date,fim date,resumo boolean)
    RETURNS TABLE(data date,conta_id text,moeda text,fuso text,politica_atribuicao text,anuncio_id text,
      anuncios bigint,investimento_original numeric, investimento_comprovado numeric,pedidos_confirmados numeric,
      receita_confirmada numeric,eventos_ctwa numeric,wa_1 numeric,wa_2 numeric,pendentes numeric,
      conversas_meta numeric,conversas_weni bigint,dias_parciais bigint,cpa numeric,roas numeric)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $fn$
      SELECT v.data,v.conta_id,v.moeda,v.fuso,v.politica_atribuicao,v.anuncio_id,
        v.anuncios,v.investimento_original,v.investimento_comprovado,v.pedidos_confirmados,
        v.receita_confirmada,v.eventos_ctwa,v.wa_1,v.wa_2,v.pendentes,
        v.conversas_meta,v.conversas_weni,v.dias_parciais,v.cpa,v.roas
      FROM farma.ds_veiculacao_meta_v3(inicio,fim,resumo) v
      ORDER BY v.conta_id,v.moeda,v.fuso,v.politica_atribuicao,v.anuncio_id
    $fn$""")
    conn.execute(
        "REVOKE ALL ON FUNCTION farma.ds_veiculacao_meta_v1(date,date,boolean), "
        "farma.ds_veiculacao_meta_v3(date,date,boolean) FROM PUBLIC"
    )
    conn.execute(
        "GRANT EXECUTE ON FUNCTION farma.ds_veiculacao_meta_v1(date,date,boolean), "
        "farma.ds_veiculacao_meta_v3(date,date,boolean) TO nf_ds_farma_read"
    )
    conn.execute("GRANT SELECT ON farma.ds_destinos_ctwa_diarios TO nf_ds_farma_read")
    install_commercial(conn)
    install_period_attribution(conn)
    from psycopg import sql

    rows = []
    for key, definition in METRICS.items():
        origin = (
            "Meta Insights"
            if key
            in {
                "investimento_original",
                "conversas_meta",
                "conversas_meta_informadas",
                "fatos_sem_metrica_meta",
            }
            else "Flows v2 e cadastro empresarial"
            if key in {"eventos_ctwa", "wa_1", "wa_2", "pendentes"}
            else "NexoFlow, Meta e Weni"
        )
        rows.append(
            (
                key,
                definition,
                origin,
                "conta/moeda/fuso/política no período",
                "razão das somas"
                if key in {"roas", "cpa", "roas_periodo", "cpa_periodo", "cac_periodo"}
                else "distintos"
                if key
                in {"anuncios", "conversas_weni", "clientes_atribuidos_no_periodo"}
                else "soma",
                "indisponível se nenhum fato informar a métrica"
                if key == "conversas_meta_informadas"
                else "zero quando todos os fatos informam a métrica"
                if key == "fatos_sem_metrica_meta"
                else "indisponível quando faltar cobertura, identidade ou denominador aplicável",
            )
        )
    for field, description, origin in [
        (
            "data",
            "Data inclusiva na conta. A fonte por período devolve o início selecionado.",
            "Meta Insights",
        ),
        ("conta_id", "Identificador textual da conta compartilhada.", "Meta Graph"),
        (
            "anuncio_id",
            "Identificador textual do anúncio, independente do criativo.",
            "Meta Graph",
        ),
        (
            "campanha_nome",
            "Nome mais recente informado nos fatos do anúncio no período.",
            "Meta Insights",
        ),
        ("moeda", "Moeda do investimento original.", "Meta Graph"),
        (
            "fuso",
            "Fuso da conta. Eventos Weni em America/Belem são convertidos por instante.",
            "Meta Graph e Flows",
        ),
        (
            "politica_atribuicao",
            "Versão e janelas da consulta nativa.",
            "Meta Insights",
        ),
        (
            "destino",
            "WA_1, WA_2 ou PENDENTE. Um evento entra uma vez.",
            "Weni e histórico de vínculos",
        ),
        (
            "situacao",
            "Motivo do reconhecimento ou pendência do receptor.",
            "Validação nativa",
        ),
        (
            "configurado",
            "Exclusividade na vigência do anúncio/conjunto.",
            "Configuração oficial Meta",
        ),
        (
            "cobertura",
            "Completa ou parcial no instante da coleta.",
            "Coletores FARMA e PET",
        ),
    ]:
        rows.append(
            (
                field,
                description,
                origin,
                "dimensão",
                "sem agregação",
                "ausência preservada",
            )
        )
    values = sql.SQL(",").join(
        sql.SQL("({})").format(sql.SQL(",").join(map(sql.Literal, r))) for r in rows
    )
    conn.execute(
        sql.SQL(
            "CREATE OR REPLACE VIEW farma.ds_catalogo_destinos_meta AS SELECT * FROM (VALUES {}) "
            "AS d(campo,definicao,origem,grao,agregacao,nulos)"
        ).format(values)
    )
    conn.execute("GRANT SELECT ON farma.ds_catalogo_destinos_meta TO nf_ds_farma_read")


def install_commercial(conn):
    conn.execute("""CREATE OR REPLACE FUNCTION farma.ds_veiculacao_meta_v4(inicio date,fim date,resumo boolean)
    RETURNS TABLE(data date,conta_id text,moeda text,fuso text,politica_atribuicao text,anuncio_id text,
      anuncios bigint,investimento_original numeric,investimento_comprovado numeric,pedidos_confirmados numeric,
      receita_confirmada numeric,eventos_ctwa numeric,wa_1 numeric,wa_2 numeric,pendentes numeric,
      conversas_meta numeric,conversas_weni bigint,dias_parciais bigint,cpa numeric,roas numeric,
      conversas_meta_informadas numeric,fatos_sem_metrica_meta bigint,campanha_nome text,
      pedidos_conversa_anuncio numeric,receita_conversa_anuncio numeric,pedidos_apos_conversa_7d numeric,
      receita_apos_conversa_7d numeric,novos_clientes_anuncio numeric,cac_novos_clientes numeric,
      cpa_conversa_anuncio numeric,roas_conversa_anuncio numeric,dias_comerciais_parciais bigint)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $fn$
      WITH legacy AS MATERIALIZED (
        SELECT * FROM farma.ds_veiculacao_meta_v3(inicio,fim,resumo)
      ), """ + _MEDIA_FACTS + """, base AS (
        SELECT b.conta_id,b.moeda,b.fuso,b.politica_atribuicao,b.anuncio_id,
          CASE WHEN NOT b.ambiguo THEN b.atrib_comercial END AS audit
        FROM veiculacao b WHERE b.veiculado
      ), comercial AS (
        SELECT b.conta_id,b.moeda,b.fuso,b.politica_atribuicao,
          CASE WHEN resumo THEN NULL ELSE b.anuncio_id END ad,
          sum((b.audit->>'pedidos_conversa_anuncio')::numeric) AS pedidos_diretos,
          sum((b.audit->>'receita_conversa_anuncio')::numeric) AS receita_direta,
          sum((b.audit->>'pedidos_apos_conversa_7d')::numeric) AS pedidos_posteriores,
          sum((b.audit->>'receita_apos_conversa_7d')::numeric) AS receita_posterior,
          CASE WHEN count(b.audit->>'novos_clientes_anuncio')=count(*)
            THEN sum((b.audit->>'novos_clientes_anuncio')::numeric) END AS novos,
          count(*) FILTER(WHERE b.audit->>'cobertura_comercial' IS DISTINCT FROM 'true') AS parciais
        FROM base b GROUP BY 1,2,3,4,5
      )
      SELECT l.*, c.pedidos_diretos, c.receita_direta, c.pedidos_posteriores, c.receita_posterior,
        c.novos,
        CASE WHEN c.parciais=0 AND l.moeda='BRL'
          THEN l.investimento_original/nullif(c.novos,0) END,
        CASE WHEN c.parciais=0 AND l.moeda='BRL'
          THEN l.investimento_original/nullif(c.pedidos_diretos,0) END,
        CASE WHEN c.parciais=0 AND l.moeda='BRL'
          THEN c.receita_direta/nullif(l.investimento_original,0) END,
        c.parciais
      FROM legacy l LEFT JOIN comercial c
        ON (l.conta_id,l.moeda,l.fuso,l.politica_atribuicao)=(c.conta_id,c.moeda,c.fuso,c.politica_atribuicao)
        AND l.anuncio_id IS NOT DISTINCT FROM c.ad
      ORDER BY l.conta_id,l.moeda,l.fuso,l.politica_atribuicao,l.anuncio_id
    $fn$""")
    conn.execute(
        "REVOKE ALL ON FUNCTION farma.ds_veiculacao_meta_v4(date,date,boolean) FROM PUBLIC"
    )
    conn.execute(
        "GRANT EXECUTE ON FUNCTION farma.ds_veiculacao_meta_v4(date,date,boolean) TO nf_ds_farma_read"
    )


def install_period_attribution(conn):
    # Não deixe uma data inválida abortar a leitura dos demais anúncios.
    conn.execute("""CREATE OR REPLACE FUNCTION farma.ds_instante_meta_v1(valor text)
    RETURNS timestamptz LANGUAGE sql STABLE STRICT SECURITY INVOKER SET search_path=pg_catalog AS $fn$
      SELECT CASE WHEN valor ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]([.][0-9]{1,6})?(Z|[+-][0-9]{2}:[0-9]{2})$'
        AND pg_input_is_valid(valor,'timestamptz') THEN valor::timestamptz END
    $fn$""")
    conn.execute("REVOKE ALL ON FUNCTION farma.ds_instante_meta_v1(text) FROM PUBLIC")
    # Função interna da mesma revisão READY para os dois leitores. O papel de
    # consulta só executa os agregados e a pesquisa que remove as chaves privadas.
    conn.execute("""CREATE OR REPLACE FUNCTION farma.ds_atribuicao_linhas_v2(
        inicio date,fim date)
    RETURNS TABLE(conta_id text,moeda text,fuso text,politica_atribuicao text,anuncio_id text,
      presente boolean,completa boolean,pedido jsonb)
    LANGUAGE sql STABLE SECURITY INVOKER SET search_path=pg_catalog AS $fn$
      WITH ativos AS (
        SELECT DISTINCT b.conta_id,b.moeda,b.fuso,b.politica_atribuicao,b.anuncio_id,
          b.anuncio_id ~ '^[0-9]{1,25}$' AND b.anuncio_id !~ '^0+$' identificado
        FROM farma.ds_destino_meta_base_v1 b
        WHERE b.data BETWEEN inicio AND fim AND (b.impressoes>0 OR b.investimento_original>0)
      ), fontes AS MATERIALIZED (
        -- Confira conflitos na geração inteira antes de restringir aos anúncios
        -- ativos. A pesquisa por um só dia não deve transformar um conflito em venda.
        SELECT registro->>'conta_id' conta_id,registro->>'moeda' moeda,registro->>'fuso' fuso,
          registro->>'politica_atribuicao' politica_atribuicao,registro->>'anuncio_id' anuncio_id,
          CASE WHEN pg_input_is_valid(registro->>'payload_api_json','jsonb')
            THEN (registro->>'payload_api_json')::jsonb->'nf_pedidos_periodo_v1' END valor
        FROM farma.nf_atuais WHERE tabela='Meta_Ads_Diario'
          AND registro->>'segmento'='FARMA' AND registro->>'classificacao'='FARMA'
      ), pacotes AS (
        SELECT conta_id,moeda,fuso,politica_atribuicao,anuncio_id,
          coalesce(bool_or(valor->>'criterio'='clique_168h'),false) presente,
          CASE WHEN count(DISTINCT valor)=1 THEN (array_agg(valor))[1] END evidencia
        FROM fontes WHERE valor IS NOT NULL GROUP BY 1,2,3,4,5
      ), geracoes AS (
        SELECT conta_id,moeda,fuso,politica_atribuicao,
          count(DISTINCT (evidencia->>'geracao',evidencia->>'coletado_em',
                          evidencia->>'inicio',evidencia->>'fim',evidencia->>'ultimo_clique_em'))
            FILTER(WHERE presente AND identificado)<=1 coerente
        FROM pacotes JOIN ativos USING(conta_id,moeda,fuso,politica_atribuicao,anuncio_id)
        GROUP BY 1,2,3,4
      ), formatos AS MATERIALIZED (
        SELECT p.conta_id,p.moeda,p.fuso,p.politica_atribuicao,p.anuncio_id,p.presente,
          farma.ds_instante_meta_v1(evidencia->>'coletado_em') coleta,
          farma.ds_instante_meta_v1(evidencia->>'ultimo_clique_em') ultimo_clique,
          CASE WHEN p.presente
            AND p.fuso IN (SELECT name FROM pg_timezone_names)
            AND jsonb_typeof(evidencia->'pedidos')='array'
            AND evidencia->>'cobertura' IN ('conferida','dados_parciais')
            AND evidencia->>'geracao' ~ '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
            AND evidencia->>'inicio' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
            AND evidencia->>'fim' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
            AND pg_input_is_valid(evidencia->>'inicio','date')
            AND pg_input_is_valid(evidencia->>'fim','date')
            AND evidencia->>'inicio'<=evidencia->>'fim'
            THEN evidencia END ev
        FROM pacotes p
      ), conferidos AS MATERIALIZED (
        -- A última conversa também pode não ter pedido. Sem o instante, só o
        -- fim do último dia civil da conta dá um limite seguro para a geração.
        SELECT f.*, CASE WHEN ev IS NOT NULL THEN
          CASE WHEN ev ? 'ultimo_clique_em' THEN
            to_char(ultimo_clique AT TIME ZONE fuso,'YYYY-MM-DD') BETWEEN ev->>'inicio' AND ev->>'fim'
            AND ev->>'fim'<=to_char(coleta AT TIME ZONE fuso,'YYYY-MM-DD')
            AND coleta >= ultimo_clique + interval '168 hours'
          ELSE coleta >= (((ev->>'fim')::date+1)::timestamp AT TIME ZONE fuso) + interval '168 hours'
          END END encerrada
        FROM formatos f
      ), unicos AS (
        -- Primeiro elimina a retransmissão idêntica. A mesma chave de pedido
        -- em anúncios ou versões de item diferentes é sempre inconclusiva.
        SELECT DISTINCT conta_id,moeda,fuso,politica_atribuicao,anuncio_id,
          ev->>'geracao' geracao,ev->>'inicio' de,ev->>'fim' ate,coleta,ultimo_clique,x.item
        FROM conferidos CROSS JOIN LATERAL jsonb_array_elements(ev->'pedidos') x(item)
      ), instantes AS MATERIALIZED (
        SELECT u.*,farma.ds_instante_meta_v1(item->>'clique_em') clique,
          farma.ds_instante_meta_v1(item->>'abertura_em') abertura,
          farma.ds_instante_meta_v1(item->>'emissao_em') emissao
        FROM unicos u
      ), itens AS MATERIALIZED (
        SELECT u.*,coalesce(
          count(*) OVER(PARTITION BY geracao,item->>'pedido')=1
          AND jsonb_typeof(item->'pedido')='string' AND item->>'pedido' ~ '^[a-zA-Z0-9_-]+$'
          AND item->>'vinculo' IN ('direto','posterior','sem_vinculo_conversa')
          AND item->>'receita' ~ '^[0-9]{1,30}([.][0-9]{1,2})?$'
          AND item->>'clique' BETWEEN de AND ate
          AND item->>'abertura'<=item->>'emissao'
          AND CASE WHEN ultimo_clique IS NOT NULL OR item ?| ARRAY['clique_em','abertura_em','emissao_em']
            THEN clique<=ultimo_clique AND clique<=abertura AND abertura<=emissao
              AND emissao<=clique+interval '168 hours' AND emissao<=coleta
              AND item->>'clique'=to_char(clique AT TIME ZONE fuso,'YYYY-MM-DD')
              AND item->>'abertura'=to_char(abertura AT TIME ZONE 'America/Belem','YYYY-MM-DD')
              AND item->>'emissao'=to_char(emissao AT TIME ZONE 'America/Belem','YYYY-MM-DD')
            -- Pacotes anteriores só comprovam datas civis. Recuse fatos
            -- posteriores à coleta no respectivo fuso, sem inventar horas.
            WHEN item->>'clique' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
            AND pg_input_is_valid(item->>'clique','date')
            AND item->>'abertura' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
            AND pg_input_is_valid(item->>'abertura','date')
            THEN item->>'clique'<=to_char(coleta AT TIME ZONE fuso,'YYYY-MM-DD')
              AND item->>'emissao'<=to_char(coleta AT TIME ZONE 'America/Belem','YYYY-MM-DD')
              -- O primeiro instante possível do clique precisa anteceder
              -- o fim do dia da abertura em Belém. As datas podem diferir.
              AND item->>'abertura'>=to_char((item->>'clique')::date::timestamp AT TIME ZONE fuso
                AT TIME ZONE 'America/Belem','YYYY-MM-DD')
              -- O mesmo clique precisa caber antes da abertura e no máximo
              -- 168 horas antes da emissão, mesmo ao cruzar a meia-noite.
              AND item->>'emissao'<=to_char((least(
                  ((item->>'clique')::date+1)::timestamp AT TIME ZONE fuso,
                  ((item->>'abertura')::date+1)::timestamp AT TIME ZONE 'America/Belem')
                + interval '168 hours' - interval '1 microsecond')
                AT TIME ZONE 'America/Belem','YYYY-MM-DD') END
          AND NOT EXISTS (
            SELECT FROM (VALUES (item->>'clique'),(item->>'abertura'),(item->>'emissao'),
              (coalesce(item->>'compra_anterior',item->>'emissao')),
              (coalesce(item->>'primeira_compra_desde',item->>'emissao'))) d(dia)
            WHERE dia IS NULL OR dia !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
               OR NOT pg_input_is_valid(dia,'date')
          ),false) valido
        FROM instantes u
      ), controle AS (
        SELECT conta_id,moeda,fuso,politica_atribuicao,anuncio_id,bool_and(valido) integro,
          count(DISTINCT item->>'pedido') quantidade
        FROM itens GROUP BY 1,2,3,4,5
      )
      SELECT a.conta_id,a.moeda,a.fuso,a.politica_atribuicao,a.anuncio_id,
        coalesce(c.presente,false),
        coalesce(a.identificado AND g.coerente AND c.encerrada
          AND c.ev->>'cobertura'='conferida' AND coalesce(integro,true)
          AND jsonb_typeof(c.ev->'quantidade_pedidos')='number'
          AND c.ev->>'quantidade_pedidos'=coalesce(quantidade,0)::text
          AND (c.ev->>'inicio')::date<=inicio AND (c.ev->>'fim')::date>=fim,false),
        -- A cobertura acima é de pedidos. Um vínculo válido sem comprador
        -- identificado sustenta o pedido e a receita, mas não o cálculo do CAC.
        CASE WHEN jsonb_typeof(i.item->'comprador')='string'
          AND i.item->>'comprador' ~ '^[a-zA-Z0-9_-]+$'
          THEN i.item ELSE i.item-'comprador' END
      FROM ativos a LEFT JOIN conferidos c USING(conta_id,moeda,fuso,politica_atribuicao,anuncio_id)
      LEFT JOIN geracoes g USING(conta_id,moeda,fuso,politica_atribuicao)
      LEFT JOIN controle USING(conta_id,moeda,fuso,politica_atribuicao,anuncio_id)
      LEFT JOIN itens i ON a.identificado AND g.coerente AND i.valido
        AND (a.conta_id,a.moeda,a.fuso,a.politica_atribuicao,a.anuncio_id)
          =(i.conta_id,i.moeda,i.fuso,i.politica_atribuicao,i.anuncio_id)
        AND i.item->>'clique' BETWEEN to_char(inicio,'YYYY-MM-DD') AND to_char(fim,'YYYY-MM-DD')
    $fn$""")
    conn.execute(
        "REVOKE ALL ON FUNCTION farma.ds_atribuicao_linhas_v2(date,date) FROM PUBLIC"
    )
    conn.execute("""CREATE OR REPLACE FUNCTION farma.ds_atribuicao_periodo_v2(
        inicio date,fim date,resumo boolean)
    RETURNS TABLE(conta_id text,moeda text,fuso text,politica_atribuicao text,ad text,
      pedidos numeric,receita numeric,diretos numeric,receita_direta numeric,
      posteriores numeric,receita_posterior numeric,primeiros numeric,parciais bigint,compradores numeric)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $fn$
      WITH grupos AS (
        SELECT conta_id,moeda,fuso,politica_atribuicao,
          CASE WHEN resumo THEN NULL ELSE anuncio_id END ad,
          count(pedido) n,sum((pedido->>'receita')::numeric) valor,
          count(*) FILTER(WHERE pedido->>'vinculo'='direto') d,
          sum((pedido->>'receita')::numeric) FILTER(WHERE pedido->>'vinculo'='direto') vd,
          count(*) FILTER(WHERE pedido->>'vinculo'='posterior') t,
          sum((pedido->>'receita')::numeric) FILTER(WHERE pedido->>'vinculo'='posterior') vt,
          count(*) FILTER(WHERE (pedido->>'emissao')::date BETWEEN inicio AND fim
            AND (pedido->>'primeira_compra_desde')::date<=inicio
            AND ((pedido->>'compra_anterior') IS NULL OR (pedido->>'compra_anterior')::date<inicio)) novos,
          count(*) FILTER(WHERE (pedido->>'emissao')::date BETWEEN inicio AND fim
            AND ((pedido->>'compra_anterior') IS NULL OR (pedido->>'compra_anterior')::date<inicio)
            AND ((pedido->>'primeira_compra_desde') IS NULL OR (pedido->>'primeira_compra_desde')::date>inicio)) incertos,
          count(DISTINCT coalesce(anuncio_id,'')) FILTER(WHERE NOT completa
            OR (pedido IS NOT NULL AND pedido->>'comprador' IS NULL)) parciais,
          count(pedido->>'comprador') identificados,
          count(DISTINCT pedido->>'comprador') clientes
        FROM farma.ds_atribuicao_linhas_v2(inicio,fim) GROUP BY 1,2,3,4,5
      )
      SELECT conta_id,moeda,fuso,politica_atribuicao,ad,
        CASE WHEN n>0 OR parciais=0 THEN n END,
        CASE WHEN n>0 OR parciais=0 THEN coalesce(valor,0) END,
        CASE WHEN d>0 OR parciais=0 THEN d END,
        CASE WHEN d>0 OR parciais=0 THEN coalesce(vd,0) END,
        CASE WHEN t>0 OR parciais=0 THEN t END,
        CASE WHEN t>0 OR parciais=0 THEN coalesce(vt,0) END,
        CASE WHEN identificados=n AND (novos>0 OR (parciais=0 AND incertos=0)) THEN novos END,
        parciais,
        CASE WHEN identificados=n AND (n>0 OR parciais=0) THEN clientes END
      FROM grupos
    $fn$""")
    # A assinatura anterior permanece disponível sem expor as chaves de comprador.
    conn.execute("""CREATE OR REPLACE FUNCTION farma.ds_atribuicao_periodo_v1(
        inicio date,fim date,resumo boolean)
    RETURNS TABLE(conta_id text,moeda text,fuso text,politica_atribuicao text,ad text,
      pedidos numeric,receita numeric,diretos numeric,receita_direta numeric,
      posteriores numeric,receita_posterior numeric,primeiros numeric,parciais bigint)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $fn$
      SELECT a.conta_id,a.moeda,a.fuso,a.politica_atribuicao,a.ad,a.pedidos,a.receita,
        a.diretos,a.receita_direta,a.posteriores,a.receita_posterior,a.primeiros,a.parciais
      FROM farma.ds_atribuicao_periodo_v2(inicio,fim,resumo) a
    $fn$""")
    conn.execute(
        "REVOKE ALL ON FUNCTION farma.ds_atribuicao_periodo_v1(date,date,boolean), "
        "farma.ds_atribuicao_periodo_v2(date,date,boolean) FROM PUBLIC"
    )
    conn.execute(
        "GRANT EXECUTE ON FUNCTION farma.ds_atribuicao_periodo_v1(date,date,boolean), "
        "farma.ds_atribuicao_periodo_v2(date,date,boolean) TO nf_ds_farma_read"
    )
