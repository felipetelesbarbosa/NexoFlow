# NexoFlow Academy · Delivery

No Hub, acesse Documentação e depois Academy. O atalho é /?academy=1#documentacao. No Métricas, use Ajuda e escolha Manual do NexoFlow ou Academy. O manual do Métricas é independente da documentação técnica e o painel não muda o endereço, a sessão nem o relatório de origem.

O componente LearningCenter recebe a chave da seção ativa do Delivery. A árvore do Hub em b0bbd1a oferece apenas vendas no Métricas. Na Web com as onze seções, passe a chave da seção corrente em page e condicione o botão ao acesso ao Delivery no ambiente escolhido. Preserve a navegação, o tema e os controles de acesso da árvore completa. O componente é exibido somente no Delivery. O Manual no Hub continua completo.

As aulas usam uma representação didática e simplificada da interface, dados fictícios, destaques animados, voz feminina brasileira Dora do Kokoro-82M, com processamento local em português brasileiro e legendas em português. O vídeo é H.264 com áudio AAC. Os títulos, as transcrições pesquisáveis e os pontos de entrada estão em src/academy-lessons.ts. A conclusão de uma aula é local à sessão do componente. Não há gravação de histórico no servidor.

Ao revisar uma aula, mantenha MP4, imagem de capa, legendas e transcrição alinhados. Confira respostas HTTP 206 para intervalos de vídeo, tipo text/vtt para legendas, busca por palavra sem acentos, fechamento com Escape, acesso convidado sem chamadas a APIs administrativas e largura de 390 pixels. Use npm test e npm run build. Não publique o build de uma árvore incompleta por cima da Web instalada.

## Trilha, Manual e uso em telas menores

Escolha uma aula ou pesquise por assunto. A busca ignora acentos e inclui o guia e a transcrição. Quando o resultado indica um horário, a seleção leva ao trecho. Para acompanhar a fala, use Legendas. Os controles nativos oferecem pausa e tela cheia conforme o navegador. Em uma tela pequena, experimente girar o aparelho para ler tabelas ou consulte a transcrição.

A pergunta fica abaixo do vídeo, fora da área dos controles. Use Anterior e Próxima para seguir a trilha. Aulas concluídas recebem uma marca quando o vídeo termina. Ao trocar de aula, use Continuar para voltar ao último ponto. O progresso existe na memória do componente pai. No Hub, alternar entre Academy e Manual mantém a posição. No Métricas, fechar e reabrir Ajuda mantém os pontos enquanto a mesma instância estiver montada. Recarregar a página ou desmontar o componente elimina esses dados. Nenhum histórico é gravado no servidor ou no armazenamento do navegador.

Em Ajuda, abra o Manual da página atual, a aula correspondente ou Problemas comuns. Escape fecha o painel. O conteúdo contextual não exige acesso ao Hub. O guia rápido também fica abaixo da aula. Quando a mídia está indisponível, a transcrição permanece acessível. O menu lateral da Central rola independentemente em janelas baixas e as ações do Métricas se reorganizam em linhas. A folha de impressão permanece separada.

## Testes de regressão

A edição curta substitui as 11 locuções e ajusta os cortes à fala. Em 16 de dezembro, Felipe autorizou retirar o mínimo de dois minutos para evitar repetições e esperas artificiais. O player apresenta uma capa responsiva em HTML. O histórico do Git preserva os originais. As 253 legendas e os atalhos da transcrição acompanham esta edição. A primeira revisão editorial das legendas da voz anterior havia passado de 363 para 408 trechos. Os testes verificam duração mínima de um segundo, até duas linhas de 40 caracteres, até 20 caracteres por segundo e ausência de sobreposição. Para testar saltos e retomada, o servidor de testes aceita intervalos de bytes em MP4.

Execute npm run build, npm test e npm run test:browser. O ensaio de 683 × 340 simula a área útil reduzida por ampliação. Não substitui o teste de zoom nativo ou aparelho físico. A validação da Web completa exige preservar os componentes instalados e testar separadamente as permissões reais. Nenhum build parcial deve substituir a página principal.

## Legibilidade e ritmo

A capa mantém o título branco e o fundo azul ao passar o mouse. O botão de reprodução recebe um contorno. Os horários da transcrição ocupam uma coluna própria, com dígitos alinhados e sem quebra. A linha inteira continua sendo um atalho.

As 11 aulas são animações didáticas em 1920 × 1080 a 25 quadros por segundo. Os exemplos representam partes do Métricas e podem diferir da disposição dos controles na aplicação. Nenhum quadro vem de uma captura ampliada. A cada aproximação, o desenho de textos e formas usa a resolução de saída. Em Vendas, acompanhe as linhas ao ordenar a tabela por Faturamento e depois por Pedidos. Em Meus clientes, compare as médias por pedido e por cliente.

## Campos das aulas e dos relatórios

Em 16/12/2026, a comparação usou o Delivery FarmaLíder da Web academy-hd-b0689b3f8317. A lista em `tools/academy-metricas.json` contém os indicadores na ordem de apresentação e os cabeçalhos das tabelas. A busca de pedidos por anúncio foi conferida na interface e na definição instalada de Pedidos atribuídos. O gerador da planilha do serviço de avaliações forneceu a ordem da aba Comentários, sem baixar dados de clientes.

| Aula | O que conferir |
| --- | --- |
| Resumo | Quatro cartões, incluindo Ticket médio. Vendas por dia traz Data, Delivery e Faturamento. |
| Vendas | O quarto cartão é Frete. A tabela inclui Pedidos, Produtos e Frete. |
| Meus clientes | Clientes de destaque tem três colunas. Quem comprou no período inclui Ticket médio e Última compra. |
| Pedidos dos clientes | Referência do pedido, Produtos, Quantidade e Valor do pedido após Cliente e Emissão. |
| Produtos mais vendidos | Ranking por unidades com o código, a receita e a busca pelo nome. |
| Curva ABC | Código e Participação acumulada, além da consulta de pares. |
| Anúncios | Investimento, pedidos e receita confirmados. No exemplo, quatro pedidos de um comprador geram CPA de R$ 50 e CAC do período de R$ 200. Compradores recorrentes também contam. |
| Pedidos dos Anúncios | Buscar por, ID na Meta e seis colunas, incluindo Vínculo. |
| Atendimentos | O nome da assistente é Lili na FarmaLíder. Os cartões separam tempo de resposta, atendimento e espera. |
| Avaliações | CSAT por atendente inclui Nota média. A planilha de comentários tem cinco colunas. |
| Base de clientes | Histórico sem filtro de período. Situação, Receita histórica, LTV, cidade, canal e idade. |

Os cálculos da aula são explicações. O desenho usa recortes, exemplos e destaques, sem dados reais. A estrutura se refere à versão e ao segmento conferidos. Ao alterar o Métricas, compare novamente os cabeçalhos com a tela, atualize os testes e confira as cenas antes de publicar.

## Reprodução das animações

Em hub/central-web, use Python 3.12, skia-python 144.1, NumPy, Pillow, fontconfig com Inter Regular e Bold estáticas e FFmpeg com libx264 e ffprobe.

1. Execute `python3 tools/render_academy.py check 1 2 3 4 5 6 7 8 9 10 11` para gerar miniaturas dos trechos em fhd.
2. Retire `check` para gerar os MP4 em fhd. Para uma única aula, passe apenas o número dela. O script lê o catálogo e copia o áudio AAC dos MP4 atuais sem recodificação. Preserve os originais durante o processamento.
3. Confira as cenas com a narração e as legendas antes de trocar arquivos. Se o roteiro mudar, revise a sequência de cenas no gerador e os tempos do catálogo e do WebVTT. Rode os testes novamente após a troca.
