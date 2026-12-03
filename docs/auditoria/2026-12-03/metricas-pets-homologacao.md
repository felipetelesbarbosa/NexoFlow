# Métricas Delivery Pets Líder em homologação

Conferência de 03/12/2026 em Belém. A fonte dos pedidos é o PostgreSQL da VPS. A importação usa os pedidos oficiais do segmento PET em `pet_coleta.pedidos`. A consulta do Métricas usa uma credencial de leitura da base de homologação e exige acesso ao segmento. Os fluxos de publicação e a consulta dispensam o Windows e o Google Sheets.

## Atualização dos pedidos

O término do Incremental e do Noturno em homologação aciona a atualização da visão de pedidos e grava o recibo na mesma transação. A carga verifica a identidade dos registros, as datas e a soma de produtos e frete. O recibo inicial foi `pets-hml-inicial-0312`. O recibo agendado `incremental:4106` às 17h37min04s de Belém repetiu a contagem e o valor total da carga inicial, sem duplicação. O teste manual do Noturno em homologação gerou `noturno:4134` às 18h06min54s de Belém. O Incremental agendado seguinte gerou `incremental:4136` às 18h07min08s. Os dois recibos mantiveram 1.161 pedidos distintos, dos quais 973 válidos. O teste do Noturno ocorreu antes do horário de madrugada.

Resumo, Vendas, Meus clientes, Pedidos dos clientes, Produtos mais vendidos, Curva ABC e Base de clientes leem os pedidos da VPS. Os testes percorreram a paginação das listas e compararam pedidos, produtos e compradores com os totais da consulta. A conferência incluiu novembro, 30/11 a 01/12, 01 a 03/12 e apenas 03/12. A recorrência identificada e o LTV têm a cobertura do histórico disponível. Cinco posições do histórico retornaram erro da origem na reconstrução inicial. As exclusões da última revisão Windows não puderam ser reproduzidas a partir da única cópia disponível.

## Atendimento humano

As abas Atendimentos e Avaliações leem os agregados diários do atendimento humano na Weni, guardados em `pet_metricas.weni_humano_dia` com dia único e verificação do projeto de destino. No primeiro corte, a soma diária de 01/11 a 30/11 e de 01/12 a 03/12 coincidiu em cada intervalo com a consulta da Weni para o período inteiro, inclusive por nota de uma a cinco estrelas. A nota média usa a contagem de cada nota. O corte de atendimento é independente da atualização de pedidos. Continuam pendentes a leitura recorrente do suporte humano e os resultados exclusivos do Oscarzinho.

## Conferência da interface

Frontend `pets-hml-0312-5`, API `pets-hml-0312-3`. A lista de rotas web inclui as onze abas do Pets e usa a mesma proteção de acesso da Central. As telas têm filtros de período e datas, tabelas com cabeçalho e cartões com ícones. O teste no navegador confirmou o filtro entre meses, os totais dos pedidos, as consultas do atendimento humano, a grade de duas colunas com 390 px e o tema escuro.

Anúncios e Pedidos dos Anúncios aguardam a importação da mídia e o vínculo entre clique, atendimento e pedido oficial em até 168 horas. A promoção comercial e o acionamento de campanhas de Recompra D+30 dependem da conclusão das respectivas validações.

O [roteiro do Pets para produção](pets-promocao-metricas.md) reúne o aceite por aba, as fontes pendentes e a prova exigida no primeiro corte.
