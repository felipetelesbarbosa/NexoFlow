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
4. Para o aceite da v20, use dois disparos manuais distintos no n8n com o mesmo endpoint privado `POST /v1/farma/meta/horario`. Envie os corpos `{"inicio":"2026-11-01","fim":"2026-11-24"}` e `{"inicio":"2026-11-06","fim":"2026-11-24"}`, cada um com o seu ID real no cabeçalho. Preserve o disparo agendado sem corpo. Confira a revisão `728ad93c-2333-4a59-bc03-1ebfa47755a4` nos dois recibos. Se a READY natural avançou, faça a regressão usando a cópia v20 isolada com fontes de teste correspondentes, sem retroceder o ponteiro produtivo. Os valores esperados são:

| Novembro | Investimento | Conversas | Pedidos | Receita | CPA | ROAS | Novos clientes | CAC |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 01–24 | 251,02 | 70 | 3 | 461,20 | 83,67 | 1,84 | 2 | 125,51 |
| 06–24 | 12,96 | 9 | 2 | 312,20 | 6,48 | 24,09 | 1 | 12,96 |

5. Na Central, incorpore as alterações ao checkout efetivamente implantado para preservar os ajustes visuais e de perfis posteriores. Monte somente o volume agregado, em leitura, conforme `hub/compose.central-fontes-farma-prod.yaml`. Confira nos dois filtros a revisão e os totais. O CAC de novos clientes usa evidências do mesmo filtro e grupo de mídia. Para dezembro, uma leitura completa sem veiculação permite mostrar investimento zero. O painel indica cobertura incompleta quando falta evidência e “Sem novos clientes” quando o denominador comprovado é zero.
6. Em cada agenda, confira o primeiro disparo automático e consulte de novo o recibo anterior após a rodada seguinte. O serviço usa `GET /v1/farma/{analytics|meta}/recibos/{id-n8n-ou-uuid}` com a credencial da respectiva rota. A Central oferece `GET /api/central/v1/fontes-farma/{analytics|meta}/recibos/{id-n8n-ou-uuid}` ao operador autorizado para FarmaLíder em produção. A tela de conciliação mostra o ID, o estado e o recibo mais recente. Anote início do n8n, corte e confirmação do serviço separadamente. Feche o aceite de Analytics conferindo ainda o cursor de um recorte interrompido e a leitura completa anterior.

**Reversão por serviço.** Para fontes, suspenda somente as duas agendas novas e retorne à imagem e à composição anteriores de `farma-fontes-prod`. Preserve o volume financeiro de leitura e o agregado de recibos. Para a Central, restaure as imagens API/web e as montagens anteriores em conjunto. As visões são aditivas. Se necessário suspenda o login do papel dedicado depois de retirar seu consumidor. Nenhuma dessas reversões requer alterar uma publicação, Chats, Incremental ou as permissões do analista.

### Transferências de cinco minutos

As execuções #2017, #2021 e #2027 foram despachadas. O coletor registrou leitura incompleta e janelas pendentes. O workflow publicado no repositório sinaliza erro quando a pendência persiste por 15 minutos e desativa o salvamento do corpo das execuções. Os registros fornecidos não permitem atribuir um status HTTP individual às três rodadas. No histórico privado do n8n confira apenas o nome do nó que falhou e o tipo do erro disponível. Distinga parada pelo nó de alerta, timeout do nó HTTP e falha de transporte até o serviço. Deixe a causa individual como indeterminada se os registros já expiraram.

Na próxima atualização isolada de `weni-datalake-prod`, preserve o workflow de cinco minutos e a fila SQLite e acrescente o cabeçalho dinâmico de execução presente no JSON. As tentativas parciais registram por 30 dias o ID da execução, os motivos sanitizados, a quantidade de janelas pendentes e a condição do alerta. Use leitura privada de `falhas_execucao` pelo ID. Uma reversão restaura somente a imagem e a versão anterior desse workflow, conservando o volume, os checkpoints, a cadência e o webhook existente.

### Fechamento das 00h10

O ensaio local no publicador HML confirmou aquisição e liberação. Work deve acompanhar o [ensaio com o Windows instalado](https://github.com/felipetelesbarbosa/NexoFlow/pull/42#issuecomment-7331223412) no mesmo publicador, usando o caminho real de escrita do worker. Registre a recusa do Hub com o Windows ocupando a trava, depois a recusa do Windows com o Hub ocupando a trava, ausência de efeitos e liberação final. Concilie os recibos do mesmo ciclo de Atualização Weni, Analytics e publicação, Recompra e Analytics final. Até esse aceite mantenha o escritor atual das 00h10, as 99 admissões confirmadas e os 80 casos em revisão. Uma reversão do executor exige reconciliar a última escrita e liberar a trava antes de devolver a agenda ao escritor anterior.
