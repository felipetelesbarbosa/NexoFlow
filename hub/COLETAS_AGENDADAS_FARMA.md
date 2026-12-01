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
