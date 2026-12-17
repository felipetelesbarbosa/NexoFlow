# Atualização dos avisos de conciliação

## Uso no Métricas

A página de Vendas consulta o período aplicado ao abrir, ao voltar à aba e a cada cinco minutos enquanto estiver visível. Para conferir imediatamente, aplique o período de novo. A página preserva os filtros em edição e o indicador selecionado. Durante a impressão, a consulta automática fica suspensa.

* **Já no faturamento** identifica pedidos válidos cujo comprador ou atendimento ainda está em conferência. O vínculo posterior não acrescenta uma segunda venda.
* **Fora do faturamento** conta somente pedidos explicitamente pendentes de validação financeira.
* **Cobertura incompleta** indica datas sem cobertura, quantidade desconhecida ou janelas abertas no Histórico ou Analytics. A falta de recibo não permite estimar vendas ausentes.
* Falhas temporárias mantêm o último resultado identificado como desatualizado. A perda de autorização limpa os dados e interrompe a atualização.

## Integração na Web completa

Esta árvore contém a tela de Vendas FARMA de homologação. A versão de produção tem outras páginas e o componente compartilhado de cobertura. Substituir nele os avisos baseados em datas literais pela avaliação de conferirPeriodo e usar o mesmo resultado no calendário e no PDF. Manter a fila de repasses PET separada. Não instalar esta árvore parcial sobre a versão completa.

Consumir a resposta autenticada de GET /api/central/v1/metricas/vendas no mesmo ambiente, segmento e período aplicados. Recriar a consulta ao trocar de contexto e cancelar requisições antigas. Não copiar um resultado entre identidades. Na Web completa, trocar os indicadores das páginas dependentes apenas quando pertencerem à mesma revisão. A rotina só lê o painel e não aciona o n8n, a Weni ou o publicador.

O contrato instalado inclui cobertura.dias, cobertura.janelas e cobertura.recibos_indisponiveis. As janelas em aberto usam inicio, fim e fonte (Histórico READY ou Analytics). Cada leitura substitui o conjunto anterior, inclusive quando somente Analytics mudou. Uma janela sobreposta é sinalizada uma vez por dia, independentemente do número de fontes. Uma data sai do aviso de leitura quando não há janela aberta nem lacuna diária. A ausência de recibos gera indicação própria. A resposta não informa separadamente a quantidade declarada pela origem. Não inferir paridade integral de um dia parcial só porque seus vínculos estão identificados.

## Aceite em homologação

1. Abrir um período com janela em cada fonte. Encerrar uma delas com dados simulados e verificar a permanência da outra. Repetir com a mesma revisão de vendas.
2. Encerrar a última leitura mantendo um vínculo em conferência. Conferir que a venda continua incluída e não há aviso financeiro. Verificar a impressão.
3. Simular erro temporário, resposta sem recibos e acesso revogado. Verificar que não há baixa falsa, zero fictício ou exposição depois da revogação.
4. Na árvore completa, testar as seis páginas, os dois segmentos e os dois temas. Verificar também a seleção de período, a mudança de ambiente e o saldo após uma publicação natural.

## Adaptação temporária da Web completa

Para a imagem academy-metricas-f54cb63538ae, a lógica compartilhada está em src/avisos-delivery.ts e src/conciliacao.ts. A integração tools/avisos-web.py só aceita o índice e o módulo originais com os dois SHA-256 conferidos. Não reutilizar para outra imagem. A Web publicada não é substituída pelo build incompleto da main. A adaptação preserva os demais arquivos e mantém o índice anterior na prévia.

No diretório hub/central-web com as dependências do lock instaladas, executar em pasta privada separada, usando o caminho absoluto dessa pasta como DEST.

```sh
node_modules/.bin/esbuild src/avisos-delivery.ts --bundle --format=iife --global-name=nfAvisos --target=es2022 --minify --outfile="$DEST/avisos.js"
cp src/avisos.css tools/avisos-web.py "$DEST/"
# Extrair da imagem-base conferida o índice como index.html e o módulo original como original.js.
(cd "$DEST" && python3 avisos-web.py)
```

A saída contém contextos separados de prévia e produção. Verificar a identidade da imagem-base, a sintaxe do módulo, o hash dos arquivos e a composição antes de cada troca. Usar o controle de implantação do serviço central-web, em diretórios distintos com o arquivo asset correspondente. Reverter primeiro o índice de produção e depois a prévia, sempre validando a imagem ativa. Não publicar artefatos compilados no Git.

O componente apresenta os mesmos seis campos em Resumo, Vendas, Curva ABC, Produtos mais vendidos, Meus clientes e Pedidos dos clientes. Os valores se referem a todo o período. O detalhe monetário e a contagem de pedidos vêm da consulta de vendas da mesma revisão. A API de cobertura PET não fornece contagem independente de vínculos ou repasses. Não usar seus zeros reservados como comprovação de baixa. Uma projeção HML sem os recibos de origem permanece identificada. A consulta para a página ativa respeita o ambiente e não é compartilhada entre sessões. Em caso de perda de autorização, a Web integral revalida a sessão por recarga.

A conferência automática de publicação da Web integral abrange também a homologação. A atualização adicional de cobertura ocorre a cada cinco minutos e ao retomar a aba, ainda que a revisão não tenha mudado. A rotina comercial não é disparada pelo navegador.
