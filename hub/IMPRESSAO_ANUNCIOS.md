# Impressão de Anúncios

A tabela de oito colunas de Resultados por anúncio usa ajuste automático em A4 e mantém investimento, receita e CAC na mesma linha de cada célula. O relatório conserva a revisão. Com `sintetico: true` ou `simulado: true` na resposta, a impressão identifica a simulação. Sem esse sinal, exibe a versão sem atestar que os dados são reais. A chave técnica da fonte não comprova essa condição.

Na pasta `hub/central-web`, com dependências e Chromium de teste instalados, execute `npm run build` e `npm run test:browser -- --workers=1 impressao-anuncios`. A variável opcional `NF_ADS_TEST_DIR` indica um diretório novo privado fora do repositório para os PDFs de dados fictícios. Confira as oito larguras, cabeçalhos, margens, campanha longa, moeda com três casas e continuação das páginas.

Para levar à Central instalada, integre apenas as alterações compatíveis sobre sua fonte completa. Compare telas, permissões, versão e impressão individual e conjunta. Preserve uma cópia anterior restaurável do par Web e API. Não substitua o pacote integrado pela referência reduzida de homologação.

Em tabelas com valores extensos, cada campanha ganha uma linha de identificação e duas linhas de indicadores com rótulos. A página na tela mantém as colunas anteriores.

## Vendas e impressão em conjunto

Em A4, os quatro indicadores de Vendas usam duas colunas para manter os centavos na linha do valor. O teste `impressao-vendas` usa Chromium, `pdftotext` e `pdftoppm` para conferir a venda isolada na série e no PDF, o resumo de valores extensos e a ausência de zero e de fechamento presumidos num intervalo sem cobertura. Confira também o tema escuro. A rota disponível neste ramo é a de referência FARMA.

Na Web integral isolada, repita por segmento com a mesma revisão e período. Use o seletor de impressão para comparar página individual e conjunto. Confira Resumo, Vendas, Meus clientes, Pedidos dos clientes, Base de clientes, Produtos mais vendidos, Curva ABC, Anúncios, Pedidos dos Anúncios, Atendimentos e Avaliações. Respeite os perfis de acesso. Confronte a primeira e a última linha de cada seção, as quebras de página, os gráficos de linha contínua e ponto isolado e os valores com centavos. Não acrescente vendas zero ou rótulos de fechamento nos dias desconhecidos. Se ocorrer mudança de revisão, descarte a comparação e refaça o recorte. O teste de uma tabela de seis colunas por marca não cobre o seletor instalado nem a impressão de um aparelho físico.

## Cobertura, gráfico e resposta antiga

Execute a suíte de impressão no Chromium com os utilitários Poppler. A regressão de Vendas verifica as colunas coloridas do canvas em mídia de impressão nos temas claro e grafite. Os dias 1 e 2 formam uma linha e o dia 5 aparece isolado. A ausência dos dias 3 e 4 não permite ligar os pontos. O PDF final deve manter produtos e faturamento na linha de cada data mesmo com onze algarismos antes da vírgula.

Em Anúncios, o investimento ausente bloqueia CPA, ROAS e os dois CAC mesmo se uma resposta antiga trouxer índices numéricos. A receita comprovada permanece visível na tela e no PDF. O gasto zero explícito preserva os custos zero informados e não permite dividir a receita por zero. A API continua com o mesmo contrato.

A referência Web tem nove entradas, incluindo prévias. Em cópia da aplicação integral, confronte os onze relatórios, os dois temas e as permissões por segmento. Um PDF das onze seções gerado com o leitor nativo PET não valida o seletor Web. Preserve a aplicação anterior com a API compatível para a reversão.

## Precisão de Vendas no limite da API

O teste no Chromium compara o detalhamento em tela com a extração de texto do A4 para o maior inteiro seguro em centavos. A divisão em ponto flutuante exibia R$ 90.071.992.547.409,90 em vez de R$ 90.071.992.547.409,91 e a tabela separava a fração na impressão. O leitor agora formata reais e centavos a partir do inteiro. A tabela diária usa colunas compactas no A4 a partir de doze algarismos na parte inteira em reais. Ao portar, confira também produtos terminados em ,87 e frete de R$ 0,04 na mesma linha do dia. O formato da API permanece intacto.

## Cobertura por dia em Vendas

A impressão apresenta as datas sem cobertura e os fechamentos comprovados em uma seção separada da tabela de valores. Só informe “Delivery fechado” com cobertura completa de data passada, indicação explícita de fechamento, ausência de venda e nenhuma pendência. Uma indicação de fechamento sem cobertura não vale como prova. Dias não confirmados não ganham ponto no gráfico nem linha de venda zero. Os valores já confirmados e os centavos continuam visíveis.

O ensaio em Chromium inclui 06 e 13/12 como datas sintéticas sem cobertura, uma data com fechamento comprovado e outra com fechamento alegado e consulta pendente. A prova se refere à aplicação de referência. O aceite do seletor de 11 seções exige a árvore integral instalada, mesma revisão nos PDFs e celular físico.
