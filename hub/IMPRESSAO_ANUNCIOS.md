# Impressão de Anúncios

A tabela de oito colunas de Resultados por anúncio usa ajuste automático em A4 e mantém investimento, receita e CAC na mesma linha de cada célula. O relatório conserva a revisão. Com `sintetico: true` ou `simulado: true` na resposta, a impressão identifica a simulação. Sem esse sinal, exibe a versão sem atestar que os dados são reais. A chave técnica da fonte não comprova essa condição.

Na pasta `hub/central-web`, com dependências e Chromium de teste instalados, execute `npm run build` e `npm run test:browser -- --workers=1 impressao-anuncios`. A variável opcional `NF_ADS_TEST_DIR` indica um diretório novo privado fora do repositório para os PDFs de dados fictícios. Confira as oito larguras, cabeçalhos, margens, campanha longa, moeda com três casas e continuação das páginas.

Para levar à Central instalada, integre apenas as alterações compatíveis sobre sua fonte completa. Compare telas, permissões, versão e impressão individual e conjunta. Preserve uma cópia anterior restaurável do par Web e API. Não substitua o pacote integrado pela referência reduzida de homologação.

Em tabelas com valores extensos, cada campanha ganha uma linha de identificação e duas linhas de indicadores com rótulos. A página na tela mantém as colunas anteriores.

## Vendas e impressão em conjunto

Em A4, os quatro indicadores de Vendas usam duas colunas para manter os centavos na linha do valor. O teste `impressao-vendas` usa Chromium, `pdftotext` e `pdftoppm` para conferir a venda isolada na série e no PDF, o resumo de valores extensos e a ausência de zero e de fechamento presumidos num intervalo sem cobertura. Confira também o tema escuro. A rota disponível neste ramo é a de referência FARMA.

Na Web integral isolada, repita por segmento com a mesma revisão e período. Use o seletor de impressão para comparar página individual e conjunto. Confira Resumo, Vendas, Meus clientes, Pedidos dos clientes, Base de clientes, Produtos mais vendidos, Curva ABC, Anúncios, Pedidos dos Anúncios, Atendimentos e Avaliações. Respeite os perfis de acesso. Confronte a primeira e a última linha de cada seção, as quebras de página, os gráficos de linha contínua e ponto isolado e os valores com centavos. Não acrescente vendas zero ou rótulos de fechamento nos dias desconhecidos. Se ocorrer mudança de revisão, descarte a comparação e refaça o recorte. O teste de uma tabela de seis colunas por marca não cobre o seletor instalado nem a impressão de um aparelho físico.
