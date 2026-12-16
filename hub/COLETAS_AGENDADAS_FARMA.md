# Coletas agendadas da FarmaLíder

## Chats em produção

O recibo da execução #1793 confirmou duas páginas e 162 tickets. Aplique a agenda de 15 minutos do arquivo `hub/n8n/coleta-chats-farma-prod.json` ao workflow existente `be958acdc543e8d5`. Use a mesma credencial interna e o mesmo volume do coletor. Confira o ID e o recibo da primeira execução automática. A agenda de conferência de pedidos do PR #42 é a de 30 minutos.

## Analytics e mídia de Anúncios em leitura

O serviço `farma-fontes-prod` usa fontes de produção com credenciais de leitura e volume próprio. Construa a imagem do SHA conferido e configure `hub/compose.fontes-farma-prod.yaml` com as redes privadas do n8n, do proxy FARMA e do proxy Meta, além das referências a segredos. Importe os workflows `conferir-analytics-farma-prod.json` e `conferir-meta-farma-prod.json`, vinculando os tokens internos distintos. Valide o recibo de cada disparo antes de publicar a agenda horária. Os horários das leituras são os minutos 35 e 45 da hora de Belém, respectivamente.

O Analytics lê hoje e ontem e retoma recortes incompletos pelo cursor armazenado. Compare uma leitura completa com a fonte oficial do mesmo recorte, incluindo válidos, cancelados, produtos, frete e total. Uma falha mantém o último snapshot completo e registra uma tentativa parcial. A Meta lê a conta e registra a cobertura. O recibo de mídia mantém a atribuição e o CAC pendentes até que exista prova comercial FARMA para o recorte.

## Aceite comercial de atribuição FARMA e CAC de novos clientes

No serviço HML, acrescente `hub/compose.atribuicao-meta-farma-hml.yaml` e monte dois arquivos privados somente em leitura, com os SHA-256 esperados. A captura segue o contrato de [reprodução comercial](CONFERENCIA_FONTES_FARMA_HML.md#conferir-atribuição-comercial-a-partir-de-entradas-congeladas). Ela precisa incluir os grãos FARMA, eventos CTWA, vínculos conciliados, histórico de compras e cobertura. O arquivo de referência contém `ambiente=homologacao`, `segmento=FARMA`, `inicio`, `fim`, `manifesto`, o `recibo` oficial da mesma READY HML e os agregados apurados em leitura sob `indicadores`.

Os cinco campos da referência são `pedidos_atribuidos_no_periodo`, `receita_atribuida_anuncios_com_investimento`, `investimento_brl`, `novos_clientes_historicos_comprovados` e `cac_novos_clientes_historicos`. Execute `validar-atribuicao-meta-farma-hml.json` com o mesmo recorte e consulte o resultado de `POST /v1/farma/meta/validar-atribuicao`. O aceite exige pacote comercial, cobertura conferida, prova de primeira compra e concordância dos indicadores. Valores monetários são conferidos em centavos. O recorte inicial do workflow é de 01 a 24/11/2026.

A publicação horária oficial depende da captura recorrente das evidências comerciais, do aceite acima e da virada do publicador com a trava Windows–Hub. As agendas deste guia produzem recibos e snapshots de leitura. Para suspender uma coleta ou conferência, despublique seu workflow e preserve o volume para retomada.

## Promoção das leituras horárias após o aceite de Chats e Incremental

Chats #2015 e #2029 e Incremental #2023 têm aceite próprio. Conserve os workflows, as imagens, os volumes e os cortes dessas duas rotinas. O ticket com 5xx continua elegível para releitura. A referência do serviço de fontes antes desta mudança é `947f831`.

### Fontes e painel de Anúncios

1. Confira o SHA da imagem em execução e o recibo da READY. Primeiro use uma cópia isolada para testar o SQL. Para o worker, provisione o papel dedicado `nf_fontes_farma_leitor` com LOGIN, sem associações nem permissões de escrita. Aplique `hub/fontes-atribuicao-farma.sql` como proprietário das visões. As visões dão ao worker as identidades e as evidências de pedidos necessárias para a conferência em memória. Mantenha a credencial deste papel exclusivamente no worker. A Central continua recebendo apenas agregados.
2. Na VPS, confira a composição efetiva de `hub/compose.fontes-farma-prod.yaml` com `hub/compose.fontes-atribuicao-farma-prod.yaml`. Vincule o DSN privado do leitor, o projeto e o token Flows já autorizados, as redes privadas da Meta e da FarmaLíder e a saída Weni. O alias do proxy Weni deve ser `farma-weni-egress:3128`, com GET permitido exclusivamente para org e eventos Flows v2 via TLS. Confira as permissões de leitura dos segredos pelo UID 10001 e a gravação no volume de agregados. Preserve os serviços e as permissões dos demais segmentos.
3. Atualize somente `farma-fontes-prod`. As agendas são Analytics no minuto 35 e Anúncios no minuto 45 de Belém. A Meta consulta os dias da janela móvel. O cálculo comercial usa o mês até o último dia fechado anterior ao corte da READY e à data da execução. O recibo informa as datas de mídia e, em `comercial`, as datas do cálculo, a revisão e o manifesto. O cálculo coteja a atribuição de 168 horas com os pacotes publicados e usa o histórico oficial dos compradores para o CAC. Uma cobertura parcial pode ter compras comprovadas.
4. Para o aceite da v20, use dois disparos manuais distintos no n8n com o mesmo endpoint privado `POST /v1/farma/meta/horario`. Envie os corpos `{"inicio":"2026-11-01","fim":"2026-11-24"}` e `{"inicio":"2026-11-06","fim":"2026-11-24"}`, cada um com o seu ID real no cabeçalho. Preserve o disparo agendado sem corpo. Confira a revisão `728ad93c-2333-4a59-bc03-1ebfa47755a4` nos dois recibos. Se a READY natural avançou, faça a regressão usando a cópia v20 isolada com fontes de teste correspondentes, sem retroceder o ponteiro produtivo. Os seis indicadores financeiros e de mídia observados na Central v20 são os seguintes.

| Novembro | Investimento | Conversas | Pedidos | Receita | CPA | ROAS |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 01–24 | 251,02 | 70 | 3 | 461,20 | 83,67 | 1,84 |
| 06–24 | 12,96 | 9 | 2 | 312,20 | 6,48 | 24,09 |

No replay isolado de 02/12, os dois pedidos de 06–24/11 pertenciam a um comprador com compra anterior. O denominador observado foi zero e o CAC ficou sem valor. Em 01–24/11 faltou no replay uma venda de R$ 149,00 presente na referência. O repasse da v20 identifica abertura e emissão em 02/11, com venda direta na conversa original. Comece por esse dia e tipo de vínculo. Os CACs de R$ 125,51 e R$ 12,96 continuam como testes de aritmética com compradores novos sintéticos. Para o aceite comercial, conte compradores distintos cuja primeira compra histórica comprovada caiu na janela de atribuição. A consulta auxiliar do ensaio aceitava compra anterior ao início do filtro. Para o CAC de aquisição, uma compra anterior à compra atribuída caracteriza recorrência.

No recibo, consulte `comercial.conferencia_pedidos`. Ele compara anúncio, dia da abertura, dia de emissão e receita, preservando multiplicidade e contabilizando à parte as diferenças exclusivas de tipo de vínculo. O campo `por_vinculo` compara quantidades e centavos dos pedidos diretos, posteriores e sem vínculo com a conversa original em cada fonte. Para ausências, o recibo informa a etapa mais avançada observada no conjunto do mesmo anúncio e dia de abertura: CTWA, classificação, identidade ou pedido elegível em 168 horas. Um pacote legado pode conter duas vendas indistinguíveis nesses campos. A etapa do conjunto orienta a investigação privada, sem identificar o comprador ou demonstrar a causa individual. Na consulta privada, inclua os cliques concorrentes de outros anúncios do projeto na mesma conversa. O filtro de mídia é aplicado ao resultado da atribuição. Compare os resultados com a mesma revisão, manifesto e corte. Confira também `compradores_por_evidencia_historica`. Enquanto houver divergência de pedidos ou a contagem zero estiver restrita a uma amostra, mantenha o CAC do período pendente.

5. Na Central, incorpore as alterações ao checkout efetivamente implantado para preservar os ajustes visuais e de perfis posteriores. Monte somente o volume agregado, em leitura, conforme `hub/compose.central-fontes-farma-prod.yaml`. Confira nos dois filtros a revisão e os totais. O CAC de novos clientes usa evidências do mesmo filtro e grupo de mídia. Para dezembro, uma leitura completa na mesma revisão sem veiculação permite mostrar investimento zero. Uma observação mais recente de mídia ativa no dia invalida essa prova mesmo que a leitura comercial daquela tentativa tenha falhado. O painel indica cobertura incompleta quando falta evidência e “Sem novos clientes” quando o denominador comprovado é zero.
6. Em cada agenda, confira o primeiro disparo automático e consulte de novo o recibo anterior após a rodada seguinte. O serviço usa `GET /v1/farma/{analytics|meta}/recibos/{id-n8n-ou-uuid}` com a credencial da respectiva rota. A Central oferece `GET /api/central/v1/fontes-farma/{analytics|meta}/recibos/{id-n8n-ou-uuid}` ao operador autorizado para FarmaLíder em produção. A tela de conciliação mostra o ID, o estado e o recibo mais recente. Anote início do n8n, corte e confirmação do serviço separadamente. Feche o aceite de Analytics conferindo ainda o cursor de um recorte interrompido e a leitura completa anterior.

**Reversão por serviço.** Para fontes, suspenda somente as duas agendas novas e retorne à imagem e à composição anteriores de `farma-fontes-prod`. Preserve o volume financeiro de leitura e o agregado de recibos. Para a Central, restaure as imagens API/web e as montagens anteriores em conjunto. As visões são aditivas. Se necessário suspenda o login do papel dedicado depois de retirar seu consumidor. Nenhuma dessas reversões requer alterar uma publicação, Chats, Incremental ou as permissões do analista.

### Transferências de cinco minutos

As execuções #2017, #2021 e #2027 foram despachadas. O coletor registrou leitura incompleta e janelas pendentes. O workflow publicado no repositório sinaliza erro quando a pendência persiste por 15 minutos e desativa o salvamento do corpo das execuções. Os registros fornecidos não permitem atribuir um status HTTP individual às três rodadas. No histórico privado do n8n confira apenas o nome do nó que falhou e o tipo do erro disponível. Distinga parada pelo nó de alerta, timeout do nó HTTP e falha de transporte até o serviço. Deixe a causa individual como indeterminada se os registros já expiraram.

Na próxima atualização isolada de `weni-datalake-prod`, preserve o workflow de cinco minutos e a fila SQLite e acrescente o cabeçalho dinâmico de execução presente no JSON. As tentativas parciais registram por 30 dias o ID da execução, os motivos sanitizados, a quantidade de janelas pendentes e a condição do alerta. Use leitura privada de `falhas_execucao` pelo ID. Uma reversão restaura somente a imagem e a versão anterior desse workflow, conservando o volume, os checkpoints, a cadência e o webhook existente.

### Fechamento das 00h10

O ensaio local no publicador HML confirmou aquisição e liberação. Work deve acompanhar o [ensaio com o Windows instalado](https://github.com/felipetelesbarbosa/NexoFlow/pull/42#issuecomment-7331223412) no mesmo publicador, usando o caminho real de escrita do worker. Registre a recusa do Hub com o Windows ocupando a trava, depois a recusa do Windows com o Hub ocupando a trava, ausência de efeitos e liberação final. Concilie os recibos do mesmo ciclo de Atualização Weni, Analytics e publicação, Recompra e Analytics final. Até esse aceite mantenha o escritor atual das 00h10, as 99 admissões confirmadas e os 80 casos em revisão. Uma reversão do executor exige reconciliar a última escrita e liberar a trava antes de devolver a agenda ao escritor anterior.

### Retomar a classificação Weni no replay de Anúncios

No worker de fontes, cada tentativa relê os CTWAs do recorte. O checkpoint privado reutiliza consultas de classificação integralmente paginadas quando os eventos, projeto, ambiente, corte, período, revisão e manifesto são os mesmos. O primeiro contato com página incompleta é consultado desde a primeira página na tentativa seguinte. Um timeout durante a aquisição inicial dos CTWAs ainda exige repetir essa leitura. Os dados intermediários contêm posições, horários, a indicação de atendimento humano e identificadores de conversa derivados para a geração. O banco fica no volume privado do worker. O leitor da Central recebe somente agregados. A conclusão descarta o checkpoint; a próxima abertura do banco também descarta gerações iniciadas há pelo menos 24 horas.

**Aceite na cópia v20.** No serviço de fontes de homologação com os leitores privados Weni, Meta e PostgreSQL HML montados, execute o trecho abaixo com o Python da imagem. Use a mesma pasta persistente de homologação entre tentativas. O caminho autenticado do worker valida o projeto e a revisão. O replay faz leituras com o mesmo orçamento de 12 minutos da rota recorrente.

```python
from datetime import date
from time import monotonic

from nexoflow_hub.cloud_source_checks import STATE, exclusive, meta_observation
from nexoflow_hub.commercial_feed import ClassificationPending, commercial_period
from nexoflow_hub.real_read_probe import meta_client_from_worker
from nexoflow_hub.real_read_transport import require_scope

require_scope()
first, last = date(2026, 11, 1), date(2026, 11, 24)
with exclusive("meta-comercial", directory=STATE):
    deadline = monotonic() + 720
    with meta_client_from_worker(deadline=deadline) as source:
        media = meta_observation(source, first, last)
    try:
        result = commercial_period(first, last, media, deadline, checkpoint_dir=STATE)
    except ClassificationPending as pending:
        print(str(pending), pending.progress)
    else:
        print(result)
```

Se houver interrupção nas classificações, repita o recorte e confira revisão, manifesto, corte e os contadores `confirmadas`, `reaproveitadas` e `total`. A execução precisa completar todas as consultas para calcular o resultado. Repita também 06–24/11 e compare os agregados finais com o diagnóstico em lotes. Na rota recorrente, a tentativa parcial apresenta `classificacoes_weni` no recibo; ao concluir a apuração, o campo está em `comercial.classificacoes_weni`. Confira o recibo da tentativa anterior depois da retomada. Para reverter, restaure a imagem de fontes anterior e preserve o volume. O checkpoint é independente das tabelas de recibos, da READY e do cursor do Analytics.

No corte de 02/12 às 06h48, a compra de 14.900 centavos em 02/11 tinha emissão confirmada e vínculo direto no pacote v20. Os sete eventos do anúncio naquele dia e a exportação de salas encontrada não comprovaram o clique da identidade oficial do pedido. Mantenha essa diferença explícita até recuperar uma evidência individual compatível com o corte original. A retomada técnica não resolve a atribuição comercial.

### Recibo do Analytics após falha HTTP

Na conferência da execução #2459, em 02/12/2026, houve conexão TLS com a origem externa. A consulta diagnóstica da primeira página de 01–02/12 retornou HTTP 500 em quatro tentativas. O recibo daquela versão é parcial e conserva a página 1.

Na candidata, quando o cliente esgota a consulta com 429 ou 5xx, o recibo parcial registra o status da última resposta HTTP e a quantidade de tentativas da página (`http_origem` e `tentativas_na_pagina`). Essa quantidade pode incluir tentativas com desfechos diferentes. Falha de transporte sem resposta final conserva o motivo genérico. Respostas, parâmetros e mensagens da origem ficam fora do recibo. Consulte o mesmo recibo pelo UUID e pelo ID do n8n depois de outra tentativa. Conserve a geração, o cursor e o último snapshot completo. A agenda do minuto 35 depende de paginação integral e conferência dos totais em centavos.

### Operar as agendas com um recorte em espera

Felipe autorizou as leituras independentes enquanto a origem investiga 01–02/12/2026. Na composição privada do worker de produção, defina `HUB_ANALYTICS_RECORTE_EM_ESPERA=2026-12-01/2026-12-02`. A opção está vazia por padrão. Faça backup do volume e guarde o digest da imagem e a versão das duas agendas antes da atualização.

* **Analytics, minuto 35.** Execute o workflow existente sem corpo e com o ID real do n8n. Em 02/12, espere um recibo parcial com `RECORTE_ANALYTICS_EM_ESPERA` e zero tentativas na origem. O worker preserva o SQLite e o marcador do recorte no subdiretório privado do mesmo volume, sob a trava de Analytics. Em 03/12 consulta somente 03/12. Em 04/12 retoma a sobreposição habitual de ontem e hoje. Outros recortes já em andamento preservam o cursor. Confira o recibo da primeira rodada automática, as datas e o último snapshot completo. O aceite dos valores de cada novo recorte depende da paginação completa e dos totais em centavos. A espera técnica gera recibos de leitura e mantém o intervalo financeiro aberto.
* **Anúncios, minuto 45.** Aplique o override dos leitores privados indicado acima. Faça uma chamada de leitura pelo workflow existente e publique sua agenda com corpo vazio. Confirme a leitura de mídia e a situação comercial por revisão. Enquanto a cobertura estiver parcial, preserve a indicação no painel e o CAC indisponível. Vincule um zero de investimento à cobertura comprovada do período. Confira a primeira execução automática pelo ID e UUID no Hub e na Central.
* **Retomar o histórico.** Quando a origem recuperar a página, envie uma chamada manual autenticada pelo n8n a `POST /v1/farma/analytics/horario` com `{"inicio":"2026-12-01","fim":"2026-12-02"}` e um novo ID de execução. O serviço exige o marcador daquele recorte arquivado, usa a mesma trava e retoma seu cursor. Ao concluir, guarda o snapshot recuperado na pasta do recorte. Confira o recibo com `reconferencia_em_espera=true`, as datas, a cobertura e os totais. A última leitura corrente continua disponível. Retire a configuração de espera depois da recuperação e da passagem do período.
* **Reversão.** Despublique somente a agenda afetada, aguarde a liberação da trava e restaure seu workflow e a imagem anteriores. Preserve no volume os recibos emitidos desde a troca e a pasta do recorte em espera. A imagem anterior desconhece essa pasta. Mantenha o Analytics pausado até voltar a uma versão que consiga retomá-la. Conserve as demais agendas nas cadências já aceitas.

Para o diagnóstico da API, o contrato envia `GET /api/Delivery/pedidos/farma` com `dataInicio=2026-12-01`, `dataFim=2026-12-02T23:59:59.999999`, `pagina=1` e `limite=25`. A precisão do horário final preserva pedidos emitidos no último dia. Correlacione o log interno da API com o horário da execução #2459 (02/12 às 07h40 de Belém) e o diagnóstico de quatro respostas HTTP 500. A exceção interna, o registro eventualmente afetado e a influência da migração de banco ainda são desconhecidos.

### Retomada de dias fechados enquanto a origem falha

Na chamada horária de Analytics sem período explícito, um cursor antigo pode reter todas as rodadas. Sob a mesma trava, o coletor registra os dias entre o fim desse cursor e ontem em `analytics-dias-pendentes.json`. Nas horas pares de Belém mantém a tentativa principal. Nas ímpares pode conferir um dia fechado, priorizando menos tentativas e, no empate, a data mais recente. Continua havendo apenas um recorte por disparo. A fila não inclui o período colocado explicitamente em espera. Um HTTP 429 na última tentativa impede a alternância, mantendo o controle de limite do transporte.

Cada recorte usa seu próprio subdiretório `analytics-dia-AAAA-MM-DD`, marcador e SQLite. O campo `retomada_diaria` identifica essa escolha. `dia_confirmado` só fica verdadeiro após paginação e conferência financeira completas. O recibo permanece parcial enquanto `recorte_principal_pendente` for verdadeiro. O coletor salva o recibo antes de retirar a data da fila. O relatório e o SQLite principais são preservados. A leitura de Analytics não publica no Métricas.

Conferir em cópia privada o cursor principal, a última leitura, o recibo por ID n8n, a página após reinício e o intervalo em espera. A rota HML com período explícito tem contrato diferente da rota horária. Validar a rota horária em instância segregada e comparar a imagem e os módulos montados antes de promover. Para retornar, restaurar o serviço de fontes anterior sem alterar o volume. Guardar a fila e os subdiretórios para retomada em versão compatível. A versão anterior mantém o cursor principal e desconhece a fila adicional.

### Recuperação de primeira página no Analytics

O SQLite de cada recorte mantém a opção de formato para a próxima rodada. Se a página inicial falhar com 5xx ou timeout antes de qualquer progresso, a próxima consulta pode usar `dataInicio` à meia-noite e `dataFim` às 23h59min59s com seis casas fracionárias, preservando os mesmos limites em Belém. Um 429 conserva o formato. Cada formato usa uma chave própria de paginação. Uma resposta vazia após essa falha preserva a pendência e a última leitura confirmada até haver prova suficiente. Não há nova tentativa de outro formato no mesmo disparo. Confira `pagina_inicial`, `proxima_pagina`, `formato_periodo`, `limite`, as datas e o ID da execução no recibo. Uma leitura diária confirmada mantém o recorte principal em aberto quando houver saldo.
