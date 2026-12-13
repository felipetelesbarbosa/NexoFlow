# Conferência de BI_Vendas e BI_Pedidos FARMA

O Work encontrou um resumo diário acima da receita de produtos e um pedido duplicado no detalhe, apesar da contagem distinta correta. A planilha e o PostgreSQL reproduziam o mesmo resumo importado. O problema atinge as consultas do relatório. A recuperação dos itens de novembro já foi conciliada pelo Work.

## O que muda na leitura

- `farma.ds_bi_vendas` agrupa as vendas válidas de `ds_bi_clientes_vendas` por dia, com produtos, frete e total em colunas separadas. A quantidade vem de `ds_bi_itens`, agregada por venda antes do vínculo com o cabeçalho. O histórico vigente e as exclusões já fazem parte dessas duas fontes. Uma venda apenas operacional continua entrando se elegível. O histórico LTV continua com seu universo próprio.
- A contagem de compradores é distinta no dia. Para compradores distintos em um período, usar a identidade do cliente no detalhe de vendas. O agregado antigo conserva o texto original de `atualizado_em` e o dia explicitamente registrado com zero pedidos. Uma data sem cobertura não ganha movimento artificial.
- `farma.ds_bi_pedidos` projeta o cabeçalho histórico vigente uma vez por ID oficial e aplica as exclusões. Reutiliza metadados operacionais do mesmo cliente quando a associação é inequívoca. Sem histórico, chaves concorrentes que não permitem identificar a venda com segurança produzem erro de leitura. Registros de contingência sem ID conservam sua chave.
- Os dois nomes, tipos, campos, permissões e dependências das fontes permanecem compatíveis. O modo de consulta ABC, a visão de LTV e o conector Apps Script conservam o contrato em uso.

### Emissão, confirmação e pagamento

No Analytics de FARMA e PET, a venda pertence ao dia da emissão do pedido em Belém. `farmalider_confirmado_em` registra quando a API foi consultada. O pedido confirmado pela API entra na série pelos estados válidos de venda, inclusive `-1` (pendente de pagamento). Os campos `faturamento_total`, `faturamento` e `faturamento_confirmado_api` de `BI_Vendas` representam o mesmo valor para manter a compatibilidade dos relatórios. Somá-los duplicaria a receita.

O controle `ultima_execucao_fechamento_vendas` registra a data de emissão, o instante da observação e a base da taxa para o dia da carga. Dentro do valor emitido observado, destaca os pedidos já concluídos (estado `2`) e os pendentes de pagamento (estado `-1`). Os demais estados válidos também entram no emitido. Forma de pagamento, conclusão e consulta à API não comprovam liquidação. O campo `valor_pago` fica nulo até existir uma fonte de pagamento com vínculo ao pedido, data e valor. O controle descreve a última observação e não substitui uma série histórica de pagamentos.

O agregador exige valores financeiros não negativos, legíveis e representáveis em centavos. Frete ausente continua valendo zero. Sem total de faturamento registrado, usa produtos mais frete. Se o valor registrado em `valor_total_faturamento` divergir da soma, mantém o registrado e informa a diferença no aviso da venda. Um total bruto divergente em `total_api` também gera aviso e não substitui o faturamento calculado pela integração. O aviso traz a chave de venda usada no BI, a fonte e a diferença com sinal. O histórico paginado mantém sua própria validação de cabeçalho.

### Taxa de confirmação diária

No Analytics de FARMA e PET, `taxa_confirmacao_pct` usa a quantidade de pedidos confirmados dividida pelo total de pedidos elegíveis distintos do dia, em percentual. Um pedido `NAO_CONFIRMADO_API` entra apenas no denominador se passar pelos mesmos critérios de identidade, chave, validação e estado de venda. Cancelamentos, pagamento zero e erros de validação ficam de fora. Uma venda de R$ 105 e uma pendência elegível resultam em 50%, uma venda, faturamento de R$ 105 e tíquete médio de R$ 105.

Sem candidato elegível, o Analytics deixa a taxa indisponível. Havendo apenas candidatos pendentes, a taxa é 0%. A visão FARMA conserva a taxa de `BI_Vendas` quando as contagens de pedidos e confirmações da projeção ativa coincidem com o número de vendas conciliadas do dia. Se faltar o resumo ou houver divergência, a consulta diária mantém os valores financeiros e devolve a taxa nula. Agregar taxas sem cobertura continua bloqueado. A quantidade de candidatos não consta do resumo publicado. Por isso, a conferência das contagens não comprova a identidade de todos os candidatos nem corrige uma taxa antiga calculada com a regra anterior. A correção desses dias requer recalcular e publicar o resumo a partir dos pedidos de origem.

## Procedimento para o Work

Executar na VPS pelo canal privado existente. O Work registrou os cinco desvios na READY v2. Conferir seu UUID no recibo da recuperação e na publicação ativa, e registrar SHA da imagem anterior do **leitor FARMA**, cópia do relatório e corte em America/Belem. Se a versão já mudou, obter os controles do novo corte antes de prosseguir. Usar primeiro o ambiente de homologação representativo quando disponível. Em banco compartilhado, instalar as definições altera imediatamente a leitura daqueles que já consultam essas duas visões PostgreSQL.

No checkout limpo do SHA aprovado, conferir CI e CodeQL. No shell Linux, definir `sha`, `REVISAO`, `AMBIENTE` (`homologacao` ou `producao`), `BANCO`, `PG_CONTAINER`, `PG_ADMIN`, `REDE_PG` e `DSN_ADMIN` com o ambiente e o arquivo de DSN privados já conferidos. O cliente psql abaixo usa a autenticação local já provisionada no contêiner PostgreSQL. Os comandos exigem acesso administrativo ao banco Data Studio correspondente e espaço para evidências agregadas.

```bash
set -euo pipefail
umask 077
: "${REVISAO:?UUID da publicação ativa após a recuperação}"
: "${PG_CONTAINER:?}" "${PG_ADMIN:?}" "${REDE_PG:?}" "${DSN_ADMIN:?}"
case "${AMBIENTE:?}:${BANCO:?}" in
  homologacao:nexoflow_datastudio_homologacao|producao:nexoflow_datastudio) ;;
  *) exit 2 ;;
esac
test "$(git rev-parse HEAD)" = "${sha:?SHA aprovado}"
git diff --quiet HEAD
EVIDENCIA=$(mktemp -d /opt/nexoflow/datastudio/backups/conferencia-visoes-XXXXXXXX)
pg() { docker exec -i "$PG_CONTAINER" psql -X -v ON_ERROR_STOP=on -U "$PG_ADMIN" -d "$BANCO" "$@"; }
auditar() {
  pg -v revisao="$REVISAO" -v inicio="$1" -v fim="$2" -v somente_diferencas="$3" -f - \
    < integrations/datastudio/auditar_projecoes_farma.sql
}
definicoes() {
  pg -qAt <<'SQL'
SET search_path=pg_catalog;
SELECT format('CREATE OR REPLACE VIEW %s WITH (security_barrier=true) AS %s',
              v,pg_get_viewdef(v,false))
FROM (VALUES ('farma.ds_bi_pedidos'::regclass),('farma.ds_bi_vendas'::regclass)) AS views(v)
ORDER BY v::text;
SQL
}
definicoes > "$EVIDENCIA/antes.sql"
test "$(grep -c '^CREATE OR REPLACE VIEW' "$EVIDENCIA/antes.sql")" = 2
(cd "$EVIDENCIA" && sha256sum antes.sql > antes.sha256)
echo "$EVIDENCIA"
```

1. Rodar a conferência inicial e guardar stdout/stderr em arquivo privado. Em banco anterior à correção, o bloqueio financeiro esperado é `DS_AUDITORIA_PROJECOES_DIVERGENTES`, com as datas e os agregados já emitidos. Conferir o UUID, os desvios e a origem da diferença antes de instalar. Preservar o backup do banco e `antes.sql` para reversão.

```bash
if auditar 2026-01-01 2026-11-15 true > "$EVIDENCIA/antes.txt" 2> "$EVIDENCIA/antes.err"; then
  echo 'Leitura inicial conciliada. Confira se as definições já foram atualizadas.'
else
  rc=$?
  if [ "$rc" -ne 3 ] || ! grep -q 'ERROR: *DS_AUDITORIA_PROJECOES_DIVERGENTES' "$EVIDENCIA/antes.err"; then
    cat "$EVIDENCIA/antes.err" >&2
    exit "$rc"
  fi
  cat "$EVIDENCIA/antes.txt"
fi
```

2. Construir a imagem e instalar somente as duas visões. O comando verifica banco, hash do contrato, UUID e estado, impede outro escritor no segmento e executa as duas definições na mesma transação. A modalidade de instalação não executa migração geral, importação, fechamento ou alteração de grants.

```bash
docker build --build-arg NEXOFLOW_SOURCE_SHA="$sha" \
  -f integrations/datastudio/Dockerfile -t "nexoflow-datastudio:$sha" .
docker run --rm --network "$REDE_PG" --read-only --cap-drop ALL \
  --security-opt no-new-privileges --user "$(id -u):$(id -g)" \
  -v "$DSN_ADMIN:/run/secrets/admin-dsn:ro" "nexoflow-datastudio:$sha" \
  python -m integrations.datastudio.admin --dsn-file /run/secrets/admin-dsn \
  --ambiente "$AMBIENTE" --segmento FARMA --atualizar-visoes-farma "$REVISAO"
definicoes > "$EVIDENCIA/instaladas.sql"
```

3. No Compose e projeto privados em uso, apontar **somente** `datastudio-farma-read` à imagem desse SHA e executar `docker compose up -d --no-deps datastudio-farma-read`. Conferir o healthcheck e o SHA da imagem efetivamente em execução. O leitor utiliza o plano de consulta apropriado ao volume, o mesmo limite de tempo e a revisão consistente. O publicador continua na imagem anterior.
4. Executar na mesma READY. O SQL usa uma transação somente leitura por execução e compara cada dia e o período inteiro. Com `true` emite os desvios e TOTAL; com `false`, todos os recortes. O código zero exige concordância diária e do LTV. Preservar os arquivos inclusive quando houver erro.

```bash
auditar 2026-01-01 2026-11-15 true > "$EVIDENCIA/conferencia-anual.txt"
auditar 2026-04-11 2026-04-11 false > "$EVIDENCIA/conferencia-11-04.txt"
auditar 2026-04-29 2026-04-29 false > "$EVIDENCIA/conferencia-29-04.txt"
auditar 2026-11-09 2026-11-12 false > "$EVIDENCIA/conferencia-recuperacao.txt"
```

5. Na cópia do Looker, atualizar as cinco fontes PostgreSQL na mesma revisão e conferir produtos, frete, faturamento e pedidos por dia. Em Pedidos, usar `venda_valida = 1` para receita e comparar contagem de linhas com distintos de `pedido_id`. Em Itens usar `SUM(receita_item)`. Em Vendas comparar `SUM(faturamento_produtos)` com Itens e ABC. Conferir o frete separadamente. Usar a seguinte matriz junto à evidência privada da READY v2. Todos os deltas de pedidos, produtos e frete devem chegar a zero em cada dia e no TOTAL anual.

   | Dia de 2026 | Conferência que o Work deve repetir |
   |---|---|
   | 11/04 | BI_Vendas menos BI_Clientes_Vendas para a correção de produtos. Separadamente, BI_Pedidos menos BI_Clientes_Vendas para linhas, frete e faturamento do cabeçalho duplicado. |
   | 29/04 | O pedido com exclusão explícita fica fora da receita e da contagem. |
   | 04/05 | Três pedidos válidos presentes só no histórico entram no dia. |
   | 22/06 | Produtos refletem o cabeçalho histórico vigente. |
   | 30/07 | Um pedido válido presente só no histórico entra no dia. |

   Conferir as vendas por cliente e o LTV acumulado no próprio universo histórico.
6. Repetir no gráfico de Compras juntas, de 01/01 a 15/11/2026, com `pares_escopo=TOP`, `pares_limite=25` e escopo explícito no título. Conferir ordenação, contagens por par, versão e universo com o leitor do mesmo corte. Validar também o período curto e o período vazio. Só liberar a troca dos gráficos após conferir as evidências na cópia.

Comparar com a planilha de controles e o recibo privados do Work para o mesmo corte. Usar o recibo para isolar o subconjunto recuperado quando houver outras vendas nas mesmas datas. Um acordo entre Planilhas e PostgreSQL no agregado importado não demonstra sua consistência com os itens. O alias ds1 (Metricas_Vendas) é outra fonte operacional; conferir suas dependências separadamente antes de usá-lo como resumo financeiro.

## Reversão das consultas

Usar uma janela administrativa sem outras alterações de visões. Conferir novamente que a publicação ativa tem o UUID auditado e que não existe escritor FARMA. Verificar o checksum privado e que as definições instaladas ainda coincidem com a evidência. Havendo alteração posterior, interromper e revisar o novo estado. Repor as duas definições anteriores na mesma transação e conferir o resultado.

```bash
(cd "$EVIDENCIA" && sha256sum -c antes.sha256)
definicoes > "$EVIDENCIA/conferencia-reversao.sql"
cmp "$EVIDENCIA/instaladas.sql" "$EVIDENCIA/conferencia-reversao.sql"
hash_instaladas=$(sha256sum "$EVIDENCIA/instaladas.sql" | cut -d' ' -f1)
{
  cat <<'SQL'
SET LOCAL statement_timeout='50s';
SET LOCAL lock_timeout='5s';
SET LOCAL search_path=pg_catalog;
SET LOCAL nexoflow.revisao = :'revisao';
SET LOCAL nexoflow.definicoes = :'def_hash';
DO $$BEGIN
  PERFORM 1 FROM controle.nf_publicacoes WHERE segmento='FARMA'
    AND execucao=current_setting('nexoflow.revisao')::uuid FOR UPDATE;
  IF NOT FOUND OR EXISTS (SELECT 1 FROM controle.nf_execucoes WHERE segmento='FARMA' AND estado='WRITING')
    THEN RAISE EXCEPTION 'DS_REVISAO_FORA_DE_ORDEM'; END IF;
  IF (SELECT encode(sha256(convert_to(string_agg(
        format('CREATE OR REPLACE VIEW %s WITH (security_barrier=true) AS %s',v,pg_get_viewdef(v,false)),
        chr(10) ORDER BY v::text) || chr(10),'UTF8')),'hex')
      FROM (VALUES ('farma.ds_bi_pedidos'::regclass),('farma.ds_bi_vendas'::regclass)) AS views(v))
     IS DISTINCT FROM current_setting('nexoflow.definicoes') THEN
    RAISE EXCEPTION 'DS_DEFINICOES_ALTERADAS';
  END IF;
END$$;
SQL
  cat "$EVIDENCIA/antes.sql"
} | pg -1 -v revisao="$REVISAO" -v def_hash="$hash_instaladas" -f -
definicoes > "$EVIDENCIA/restauradas.sql"
cmp "$EVIDENCIA/antes.sql" "$EVIDENCIA/restauradas.sql"
```

Voltar a imagem anterior **somente do leitor FARMA** no Compose privado e verificar seu healthcheck. A reversão de consultas não exige reverter a recuperação de itens. Se ainda houver divergências, manter a fonte anterior nos gráficos oficiais e preservar todas as evidências.

## Evidência sintética

Em PostgreSQL 18.6, oito dos nove casos de regressão da projeção falharam sobre a versão anterior ao ajuste. As fixtures exercitam o cabeçalho repetido com frete, a venda excluída, cancelamento, correção histórica em valor e quantidade, venda presente só no operacional, cliente que compra duas vezes no dia, campos desconhecidos e dias vazios. A conta leitora restrita executou o próprio roteiro psql. Os testes administrativos verificam repetição, revisão incorreta, escritor pendente e rollback da transação caso a segunda visão falhe.

Uma regressão adicional reproduz os cinco dias no mesmo banco sintético, inclusive três vendas exclusivamente históricas em um dia e uma em outro. O teste compara o agregado importado e as quatro projeções, por dia e ao todo, e verifica que o recibo se conserva. A mesma prova foi executada em ambiente privado com os deltas em centavos informados pelo Work. A reversão das duas definições pelo procedimento acima também foi exercitada em PostgreSQL descartável.
