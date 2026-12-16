# FarmaLíder · Conferência de fontes · Homologação

O Compose sobe um serviço avulso em uma rede privada. Os workflows de Analytics e Meta Ads começam inativos e só têm disparo manual. Use as credenciais e o proxy de leitura aprovados para o ensaio FARMA. O n8n autentica cada operação com um token privado distinto. A execução não tem credenciais de publicação.

## Analytics
O serviço usa o contrato paginado e a normalização financeira que o Windows já utiliza. Cada recorte tem uma base privada própria e retoma a partir da última página confirmada. Se o total ou a composição das páginas mudar durante a consulta, a próxima rodada reinicia a janela para obter uma leitura coerente. Repetir um recorte terminado reapresenta a leitura guardada. Para uma regressão nova, use um volume descartável com o mesmo intervalo. O resumo contém contagens, total em centavos e horários. Compare com uma projeção de homologação da mesma origem e período. A READY v20 congelada serve de referência para os valores aprovados, com diferenças de corte descritas.

## Meta Ads
A consulta verifica conta, moeda, datas diárias e unicidade da combinação anúncio/dia. Os valores retornados são observações da conta e podem incluir mais de um segmento. Somente a classificação oficial por anúncio, o vínculo autorizado com as vendas e a prova de primeira compra permitem publicar os indicadores FARMA. Dados faltantes permanecem indisponíveis. O CAC continua como **Histórico de compras incompleto**. A fase de publicação deve reutilizar a classificação, política de atribuição de sete dias e recuperação de linhas omitidas do processo Windows. A cadência de produção autorizada de Anúncios é horária.

## Instalação e reversão
1. Construa a imagem em checkout separado a partir do SHA do PR. Preencha as referências privadas exigidas em `compose.fontes-farma-hml.yaml`. A rede interna deve permitir somente a rota privada pelo proxy de cada fonte. O endpoint requer as credenciais HML de cada fluxo.
2. Suba somente `farma-fontes-hml`. Importe `conferir-analytics-farma-hml.json` e `conferir-meta-farma-hml.json`, vincule os tokens e faça um disparo manual de cada fluxo. Analytics permite editar o recorte da execução manual. Meta usa os sete dias anteriores e o dia atual.
3. Confira o resumo sanitizado, a preservação da última leitura completa após falha e o ponto de retomada. Registre hora de Belém e cobertura. A implantação desse serviço HML não substitui o publicador oficial.
4. Para reverter, suspenda os disparos e pare somente o serviço novo. Mantenha o volume privado, os checkpoints e as evidências de teste.

## Conferir a publicação financeira no Linux

O piloto manual usa o SQLite do Analytics do PR #29 e projeta pedidos, itens, cobertura, resumo financeiro e LTV pelas mesmas rotinas do Windows. Confronta quantidades de pedidos recebidos, válidos e cancelados, além de produtos, frete e faturamento no PostgreSQL contra o recorte lido em centavos. Seu aceite cobre somente o histórico paginado daquele recorte. Anúncios, consolidação incremental de várias janelas e publicação comercial têm aceite próprio.

1. Conclua a leitura da janela no serviço HML e confira as pendências. Para a amostra de 27/11, a referência congelada registra 56 pedidos válidos, R$ 12.846,85 em produtos, R$ 189,81 em frete e R$ 13.036,66 de faturamento. Documente diferenças de corte.
2. Provisione uma **nova instância PostgreSQL privada e vazia**, sem ligação com o banco oficial ou a cópia congelada v20. Use o nome de banco do contrato, `nexoflow_datastudio_homologacao`. Nessa instância, execute o instalador oficial `python -m integrations.datastudio.admin --dsn-file /run/secrets/admin_do_piloto --ambiente homologacao --segmento FARMA`. Como proprietário da instância de ensaio, marque o banco com `COMMENT ON DATABASE nexoflow_datastudio_homologacao IS 'nexoflow:piloto-financeiro:farma:hml'`. Provisione login e segredo privados para o papel criado `nf_ds_farma_publish`. Só esse papel é montado no processo de publicação. A abertura da primeira revisão exige versão ativa zero sob trava no servidor.
3. Compile a imagem com o Dockerfile do Hub e o argumento de build `NEXOFLOW_SOURCE_SHA` igual ao SHA completo do checkout limpo. Confira o rótulo `org.opencontainers.image.revision` e fixe o digest da imagem que será executada. O recibo oficial inclui esse SHA. Configure as quatro referências em `hub/compose.financeiro-piloto-hml.yaml` para a imagem candidata, a rede interna exclusiva do piloto, o volume de fontes existente e o arquivo privado de conexão do papel de publicação. O SQLite entra somente para leitura. Execute no checkout da candidata:

   ```sh
   docker compose -f hub/compose.financeiro-piloto-hml.yaml run --rm financeiro-piloto --inicio 2026-11-27 --fim 2026-11-27
   ```

4. Registre o UUID, a versão, o hash do manifesto, os lotes e os totais do recibo de **ensaio**. A repetição do comando com a mesma fonte recupera a mesma revisão. Se o processo cair, repita o mesmo comando após verificar a disponibilidade do banco. Ele confere os recibos e o selo já gravados. Pendências financeiras, fontes incompletas e snapshots alterados exigem revisão antes do aceite. A comparação final usa a revisão recém-confirmada no banco de ensaio. Se apresentar divergência, preserve a revisão para a investigação e mantenha o aceite pendente. Para outro recorte, use outra instância vazia.
5. O serviço é avulso e termina após a conferência. Para suspender o ensaio, interrompa os disparos manuais e preserve o banco do piloto e seus recibos. O coletor, o volume original do Analytics e a READY congelada têm ciclos independentes.

### Ampliar o ensaio com janelas completas

O modo `--janela INICIO FIM` recebe datas civis de Belém. Cada par identifica um snapshot completo do PR #29. A execução informa os recortes cobertos e as datas sem cobertura entre eles. Um dia descoberto permanece sem medição. A interseção de duas janelas deve conter os mesmos IDs e registros de pedidos. O piloto conta cada pedido oficial uma vez e recalcula os produtos, o frete, o faturamento e o LTV da união. Uma divergência de identidade, valor, estado ou população interrompe o ensaio antes da abertura de outra revisão.

1. Mantenha a instância do piloto de 27/11 e a cópia v20 separadas. Prepare **uma terceira instância privada vazia**, com o instalador e o papel dedicados descritos acima. Marque somente esse novo banco com `COMMENT ON DATABASE nexoflow_datastudio_homologacao IS 'nexoflow:piloto-financeiro:janelas:farma:hml'`. Use um projeto Compose de ensaio próprio, sua rede interna e sua referência de credencial. O modo de uma janela do PR #31 mantém a marca anterior.
2. No serviço de leitura, conclua e conserve os snapshots dos intervalos que serão testados. Exemplo com sobreposição em 27/11, para quando ambas as janelas estiverem disponíveis:

   ```sh
   docker compose -f hub/compose.financeiro-piloto-hml.yaml run --rm financeiro-piloto --janela 2026-11-26 2026-11-27
   docker compose -f hub/compose.financeiro-piloto-hml.yaml run --rm financeiro-piloto --janela 2026-11-26 2026-11-27 --janela 2026-11-27 2026-11-28
   ```

3. Confira o UUID e o manifesto da primeira revisão antes da extensão. A próxima revisão confere o recibo da base e exige todas as janelas anteriores íntegras e ao menos uma adicional. Repetir a mesma seleção, inclusive em outra ordem, recupera o mesmo recibo. Após uma interrupção, reapresente a mesma seleção e confira a retomada do lote ou do selo.
4. Compare os pedidos e valores na união com a fonte para o mesmo corte, incluindo um comprador e um pedido presentes em duas janelas. Registre os totais, cobertura por janela e recibos agregados. A consolidação usa SQLite temporário de uso exclusivo do processo. Se o espaço temporário for insuficiente, dimensione o ensaio e retome com os mesmos snapshots.
5. A atualização de uma janela histórica já confirmada exige investigação e nova referência. O modo atual cobre a extensão de uma base de ensaio com snapshots imutáveis. A revisão financeira de produção, a agenda Windows e a atribuição de Anúncios têm aceites próprios. Para suspender o ensaio, interrompa os disparos manuais e preserve o volume e os recibos do novo banco.

## Mídia FarmaLíder com a classificação da revisão

A execução manual da Meta aceita um intervalo no corpo JSON. Nesse modo calcula investimento original e conversas **somente para cada anúncio e dia já classificado como FarmaLíder** na cópia congelada. Um anúncio conhecido que aparece em uma data nova permanece fora dessa população. O relatório distingue o subtotal observado do total dos grãos classificados. Se faltar uma leitura ou a métrica, esse total permanece nulo. O relatório da conta compartilhada continua disponível no mesmo endpoint sem corpo.

1. Obtenha o UUID e o hash do manifesto no recibo oficial correspondente à cópia HML. Na conexão privada de leitura autorizada da cópia, exporte o recorte com `hub/exportar-meta-ready-hml.sql`. Use `psql -XqAt -v ON_ERROR_STOP=1`, com as variáveis `conta`, `inicio`, `fim`, `revisao` e `manifesto`. Para os dois recortes de conferência, exporte uma única vez de 01 a 24/11/2026. A transação é de leitura, verifica a revisão ativa e seleciona somente campos de mídia e o recibo. Salve o stdout em um arquivo privado com permissão de leitura para o serviço. Antes de montá-lo, verifique o sucesso do psql, a estrutura JSON e o SHA-256.
2. Na HML, adicione `hub/compose.fontes-meta-ready-hml.yaml` ao Compose de fontes. Aponte suas quatro variáveis para o caminho da exportação, SHA-256 do arquivo, UUID e hash do manifesto do recibo conferido. A montagem só fornece ao serviço o extrato de mídia. A conexão com o banco fica com o operador de leitura.
3. No workflow manual existente `NfFontesMeta29`, envie para `POST /v1/farma/meta/conferir` o corpo `{"inicio":"2026-11-01","fim":"2026-11-24"}` e depois repita com início em 06/11. Mantenha a autenticação interna Meta HML, confirme a versão no GitHub e compare as contagens que a resposta chama de “grãos” (um anúncio em um dia). Confira as consultas diretas, omissões restantes e os subtotais de investimento/conversas. O novo recibo de leitura usa arquivo distinto e só substitui a última leitura concluída nessa modalidade quando as métricas observadas coincidem com a revisão em cada anúncio/dia. A cobertura de leitura e a paridade financeira são informadas separadamente. O investimento original representa o gasto da conta nesses anúncios e dias. O gasto exclusivo FarmaLíder requer prova de destino e fica indisponível.
4. O mesmo algoritmo do Windows relê as conversas historicamente informadas quando o grão desaparece da consulta por conta. O limite é de 20 consultas diretas e o catálogo Meta deve confirmar a presença do anúncio. Uma resposta incompleta mantém a lacuna. Esta conferência não descobre anúncios exclusivos em novas datas, não substitui a prova de destino nem atribui vendas. A receita, os pedidos, o CPA, o ROAS e o CAC continuam indisponíveis aqui. A atribuição comercial de sete dias requer evidências oficiais adicionais.

## Conferir atribuição comercial a partir de entradas congeladas

O módulo `nexoflow_hub.meta_commercial_replay` executa a regra compartilhada de 168 horas e monta a evidência `nf_pedidos_periodo_v1` em memória. A saída contém contagens agregadas, pedido e receita atribuídos quando comprovados, investimento elegível, CPA, ROAS, CAC e as lacunas de cobertura. Ele usa o subconjunto financeiro de anúncios com investimento FARMA comprovado. O leitor PostgreSQL continua sendo a referência dos indicadores publicados.

Monte um JSON privado e somente leitura de uma única captura FARMA, com `ambiente=homologacao`, `segmento=FARMA`, `revisao_ready_hml` do recibo oficial da cópia, `inicio`, `fim` inclusivos em Belém e `corte` com fuso posterior ao último dia do recorte. Confronte o UUID com o recibo antes de preparar a captura. Use a mesma estrutura que alimenta `sync_native_meta`:

| Campo | Origem |
| --- | --- |
| `tabelas.Meta_Ads_Diario` e `tabelas.BI_Meta_Resultados` | Grãos diários e classificação oficial da coleta Meta, com chaves, metadados, fuso, moeda e verificação de investimento atribuível. |
| `eventos_ctwa` | Evidência de abertura associada ao anúncio, contato e data produzida pelo coletor Meta/Weni compartilhado. |
| `conversas` e `conversas_com_falha` | Classificação do Flows por URN no formato oficial e lista de leituras não confirmadas. |
| `contatos_weni` e `cadastros_farma` | Contatos do projeto FARMA e diretório oficial integral para confirmar CPF válido e único. |
| `contatos_operacionais` e `pedidos_operacionais` | Entradas Meta operacionais do publicador na revisão de referência. |
| `historico`, `pedidos_brutos` e `cobertura_historica` | `Historico_Pedidos`, `Cache_history_orders` e `BI_Cobertura_Historica`. Inclua pedidos válidos sem atribuição para conferir primeira compra. |

Execute no ambiente privado do contêiner de fontes FARMA HML com a configuração de leitura existente:

```
python -m nexoflow_hub.meta_commercial_replay --arquivo /run/secrets/recorte_atribuicao --sha256 "$HASH_DA_CAPTURA" --inicio 2026-11-01 --fim 2026-11-24
```

Repita de 06 a 24/11, compare com o diagnóstico da READY de referência e teste uma leitura de conversa com falha. Registre a lacuna e o motivo se o investimento exclusivo ou a primeira compra não puderem ser comprovados. O ensaio gera a evidência em memória. A conexão do coletor real ao publicador e o recibo de revisão nova são verificações adicionais da ativação comercial. Para retirar o ensaio, pare o comando avulso e preserve os insumos privados conforme a retenção aplicável.

## Ordem de homologação da candidata consolidada

1. A conciliação produtiva já usa o leitor em fluxo e a fila. Confira por leitura os recibos naturais, sem recriar seu serviço. Janelas observadas e janelas integralmente revalidadas são medidas distintas.
2. No piloto financeiro, prepare um PostgreSQL novo com a marca de homologação de janelas, rede isolada e credencial dedicada. Use fontes somente leitura. Confira no resultado do CLI a base, a revisão de ensaio e a contagem de lotes. Para ensaiar os recortes 26–27/11 e 27–28/11, use a seção “Ampliar o ensaio com janelas completas”. O fechamento compara as contagens e os centavos dentro da transação. Verifique uma falha de conferência preservando a READY de base, a revisão pendente e seus lotes. Retome com o mesmo conjunto de entradas. Reversão operacional desse piloto consiste em parar somente seu executor e conservar banco e volume dedicados.
3. No publicador HML, teste a trava e os recibos com Windows e executor Linux contra a mesma autoridade. Use o guia [Operação Windows, VPS e Looker](../docs/OPERACAO_WINDOWS_VPS.md) e o ensaio `hub/tests/run_noturno_adapters_hml.py` com bancos descartáveis. Confirme a chamada pelo Noturno e a Recompra avulsa. O Linux usa `NEXOFLOW_EXECUTOR=hub` na mesma CLI compartilhada. Um reinício com aplicação incerta exige conferir o executor anterior, seu recibo e os efeitos no destino. Reverta a imagem do executor somente com a trava liberada após essa conferência.
4. Com a trava comprovada, rode o Incremental manual com os destinos de homologação aprovados. Confira Update Weni, Analytics, publicação PostgreSQL, Recompra e Analytics final, com retomada depois de interrupção e de resposta perdida. Consulte os contratos autenticados do Hub e da Central e registre as etapas, o recibo e as pendências em cada caso. Mantenha o executor comercial Windows ativo até o aceite operacional de ponta a ponta.


### Confirmação da publicação após resposta perdida

No executor Hub com acesso autorizado ao PostgreSQL, a perda da resposta
HTTP de `confirmar` aciona a consulta direta da revisão, em uma transação
somente leitura e com snapshot consistente. A consulta confronta o UUID da
revisão, o manifesto selado, a versão e o UUID do ponteiro ativo com o recibo
READY. A confirmação não repete a escrita. O Windows mantém a consulta
autenticada da API quando não possui um leitor direto autorizado.

No ensaio sintético com dois bancos descartáveis, `resposta_incerta` simula
a perda da resposta HTTP após o commit e deve concluir ao recuperar o recibo
diretamente no PostgreSQL. O cenário `publicacao_conferencia_indisponivel`
simula a perda simultânea da resposta e da leitura local; deve manter
`RESPOSTA_INCERTA`, a reserva comercial e os dois checkpoints anteriores,
sem executar Recompra. Se o banco responder com revisão não confirmada ou
recibo/manifesto/ponteiro divergente, a publicação permanece bloqueada com
código específico; nenhuma nova escrita é disparada pela consulta.

Este ensaio não libera a agenda Windows nem a cadeia comercial real. Não
reexecute a execução histórica de 26/11 apenas para alterar o seu resultado.

### Conferência após erro de leitura

A rota privada `POST /v1/farma/analytics/conferir` devolve uma tentativa parcial para 429, 5xx identificados da origem e timeout. Verifique `estado`, `motivo`, `proxima_pagina`, `pagina_inicial`, `limite`, `formato_periodo` e, quando disponível, `http_origem`. O HTTP da rota interna indica que foi possível registrar a tentativa. Somente `leitura_concluida` confirma a leitura. A última tentativa e a última leitura completa são arquivos distintos. Falhas de autenticação e falhas internas continuam no fluxo de erro.

Uma falha 5xx ou timeout na primeira página sem progresso permite consultar o mesmo período com os dois horários explícitos e até 25 registros por página no próximo ciclo. O limite e os horários permanecem fixos durante a paginação. Para homologar, simule uma falha na primeira página, outra na segunda e um reinício. Verifique a sequência 1, 1, 2, 2 e os centavos de 26 pedidos sintéticos. Teste 429 sem alternância. Reverter exige a cópia correspondente do SQLite e do código, sob a trava de Analytics, preservando todos os recibos posteriores para conferência.
