# Ensaio de ordenação do Histórico FARMA

A configuração padrão mantém o critério da versão 925599a6. Na cópia isolada, use HUB_FARMA_HISTORY_OLD_QUOTA=4 para reservar as consultas 2, 4, 6 e 8 às páginas já tentadas que aguardam há mais tempo desde o prazo de releitura. Na falta de pendências elegíveis as vagas seguem a ordem habitual. O limite segue em oito chamadas, sujeito ao tempo da rodada e às pausas da fonte. A primeira chamada mantém a prioridade habitual.

Compare duas cópias da mesma fila com relógio simulado e respostas locais. Confira as 24 rodadas, as posições antigas distintas relidas, a demora para o primeiro acesso aos novos períodos, o orçamento, a geração e a cobertura. Teste uma falha 429, prazo futuro e uma rodada interrompida. Use os testes test_history_queue.py e test_history_quota.py. No cenário sintético com entradas de uma em uma hora, as posições antigas consultadas passaram de 119 para 124 entre 129 e as 12 novas foram lidas nas duas políticas. Todas as respostas forçadas foram 500. As contagens medem alcance da fila.

Antes de qualquer ativação, compare com o saldo privado em isolamento. Preserve a imagem e a composição de produção. Para desativar a opção, retire a variável e recrie somente o serviço sob trava. Se necessário, restaure a imagem da reserva verificada sem substituir o volume de fila e valide o próximo recibo e o ponteiro READY. Nunca use a observação de uma página como confirmação de cobertura financeira.

## Por que os resultados de alcance variam

O ensaio de sensibilidade usa a mesma fila inicial para as duas políticas de cada cenário. São 129 posições antigas com limite 1, 24 rodadas a cada meia hora e 12 entradas novas. O relógio e os prazos iniciais permanecem iguais nos dois cenários. Só varia a divisão entre as posições com 5 e 25 tentativas.

| Com 5 tentativas | Com 25 | Antigas distintas, padrão | Antigas distintas, reserva | Novas, ambas | Recuperadas, ambas |
|---:|---:|---:|---:|---:|---:|
| 24 | 105 | 119 | 124 | 12 | 0 |
| 105 | 24 | 105 | 129 | 12 | 0 |

Cada execução fez 192 consultas, todas com resposta 500. A distribuição das tentativas é suficiente para reproduzir os dois pares de contagens. Para atribuir a causa no ambiente real, confronte também prazos, geração, páginas por janela, ordem de entrada, hora de corte e orçamento efetivo. Separe páginas consultadas, observadas e confirmadas pelo publicador.

A seleção ignora gerações substituídas antes de consultar a origem. Um prazo alterado durante a leitura invalida a resposta mesmo quando a contagem de tentativas não muda. Uma geração antiga ainda marcada como pendente fica visível no saldo para conferência. Não há baixa retroativa. O teste de Retry-After reabre o banco com o prazo persistido e exige zero acessos externos. A variável opcional continua ausente por padrão.

## Redução do número de páginas

Se a página 2 estava pendente e a origem passou a informar apenas uma página, insistir na página 2 não comprova a primeira. A fila só abre outra geração ao receber HTTP 200 com lista vazia, página e limite exatos e totalizadores inteiros compatíveis com a redução. O executor verifica de novo a tentativa e o prazo na transação. Conserva pedidos e recibos anteriores, aguarda 30 minutos e volta à primeira página. A resposta fora do intervalo nunca dá baixa nem atesta cobertura financeira. Um 404 fora da primeira página continua pendente.

O teste de redução usa SQLite reaberto, mistura respostas inválidas antes da redução e confere as duas gerações depois da releitura. Repita na cópia com as duas políticas, sem tocar na fila ativa. A mudança não requer migração nem altera a opção de reserva ou o contrato de publicação.

## Indisponibilidade da origem

HTTP 502, 503 e 504 encerram a rodada após registrar o prazo de retomada da página. A posição, o tamanho e a geração ficam preservados. A divisão de uma página em consultas unitárias continua disponível para HTTP 500. O ensaio de regressão exige uma chamada por rodada durante a indisponibilidade e a leitura da página original após a recuperação. O publicador ainda precisa confirmar a cobertura comercial.

### Representação de data no Histórico FARMA

Para uma posição unitária com HTTP 500, a próxima tentativa elegível alterna hora civil em segundos e em milissegundos, sem adicionar consultas às oito da rodada. As duas extremidades conservam a mesma hora e a mesma janela. Não acrescentar offset automaticamente. O ensaio no serviço de origem encontrou pedidos diferentes ao fazê-lo.

Priorizar a resposta 200 com conteúdo válido. Uma resposta 404 indica ausência no intervalo consultado. Na representação alternativa, uma página vazia ou com total divergente não substitui o cursor anterior. Manter a posição para conferência pelo formato original. HTTP 500 indica falha da API e conserva a pendência. Somente o recibo da mesma posição e geração autoriza a baixa, independentemente da forma de representar a data.
