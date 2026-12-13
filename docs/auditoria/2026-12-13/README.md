# Confiabilidade da operação e dos indicadores

Revisão de 13/12/2026, horário de Belém. O ponto de partida é a [main 3f7c8a6](https://github.com/felipetelesbarbosa/NexoFlow/commit/3f7c8a64d9313cb5ddf551523ddf2602599e95b3). O código em `app/` nessa base coincide com a [distribuição Windows 1.5.65](https://github.com/felipetelesbarbosa/NexoFlow/releases/tag/v1.5.65). A candidata 1.5.66 exige testes do pacote e distribuição separada. Nenhuma alteração de código transfere a responsabilidade pela escrita comercial.

## O que os testes demonstram

| Área | Antes | Resultado esperado da candidata |
| --- | --- | --- |
| Resumo financeiro | Duas cópias do mesmo pedido de R$ 105 geravam um pedido e R$ 210 de faturamento e tíquete | Um pedido, R$ 105 e os itens contados uma vez. Valores, cliente ou status divergentes no mesmo lote impedem somar as versões. Reconciliar a divergência na origem. |
| Taxa de confirmação | Com um pedido confirmado e outro elegível sem confirmação, o resumo retornava 100% | 50%. O pendente participa só da base de cálculo. Uma venda e R$ 105 de receita no teste. Cancelamentos, vínculos rejeitados e entradas inválidas ficam de fora. |
| Visão de vendas FARMA | A visão devolvia 100 quando havia venda | Verificar a taxa da publicação correspondente e as contagens por dia. Preservar o valor de vendas mesmo com taxa indisponível no detalhe. [Critérios da projeção](../../CONFERENCIA%20BI%20VENDAS%20E%20PEDIDOS%20FARMA.md). |
| Trabalho repetido | Mil pedidos no resumo geravam 4 mil decomposições e 3 mil validações | Mil de cada. A redução de chamadas não quantifica o tempo ou o pico de memória. |
| Weni e Recompra | A simulação PET e a conferência podiam alcançar a finalização gravável. A primeira parte da carga podia persistir o plano na simulação | Verificar ausência de escrita comercial, inclusive em erro. Arquivos privados de revisão são permitidos. Confirmar a parte somente na aplicação validada. |
| Retirada preventiva | Regra fixa de grupo e/ou prazo em Weni e Delivery | Usar o grupo da marca e preservar o dia D+25 FARMA ou D+30 PET. Por vencimento, retirar a partir de D+26 ou D+31. Data ausente, inválida ou futura não comprova expiração. Recusa, cancelamento e regra de 168 horas de consulta inconclusiva têm verificações próprias. |
| Calendário | A falta de vendas no domingo podia indicar fechamento mesmo sem leitura | Mostrar dia especial, funcionamento e cobertura separadamente. Conservar vendas parciais e assinalar dias sem leitura também na impressão. |

Os cenários acima são sintéticos. Em produção, confirmar o impacto somando por ID oficial de pedido e revisão e conferindo os centavos. Preservar linhas de produto legítimas mesmo quando forem idênticas. Itens sem chave e sem posição não oferecem prova suficiente para descartar repetições. A mudança de código não recalcula taxas históricas.

## Hub e Central

Entre [27/11](https://github.com/felipetelesbarbosa/NexoFlow/actions/runs/45926579839) e [13/12](https://github.com/felipetelesbarbosa/NexoFlow/actions/runs/49125258684), as 20 execuções por push do workflow de homologação Linux em main falharam após o [último sucesso anterior](https://github.com/felipetelesbarbosa/NexoFlow/actions/runs/45912866749). Os oito erros de tipagem do adaptador do Noturno incluíam a resolução da raiz do projeto, linhas de banco e parâmetros dos grupos. A interface tinha resultado próprio e passou no corte mais recente. O ensaio local da Central ainda revelou expectativas antigas para os campos da sessão e os motivos de uma tarefa parcial. Conferir os dois trabalhos da CI no SHA candidato.

**Cuidado na implantação.** No corte acima, a navegação versionada em `hub/central-web/src/app.tsx` disponibiliza apenas Vendas no Métricas. O leitor em `hub/nexoflow_hub/metricas.py` lê FARMA em uma transação consistente e admite conferir uma revisão esperada. A versão operacional descrita tem mais telas e também atende PET. Preservar as imagens instaladas até recuperar o código completo, comparar as diferenças e aplicar as correções na mesma base. O piloto de homologação não serve de imagem substituta.

Para o calendário, a interface aceita `cobertura.dias` opcional, com data ISO, situação da leitura e, se confirmado para o segmento, `funcionamento` igual a `programado`, `aberto` ou `fechado`. Um dia completo sem movimento pode confirmar zero. Um domingo isolado não informa a escala da loja. O leitor básico descrito acima fornece as vendas, sem a escala diária. A informação adicional depende da fonte operacional. O gráfico, a tabela e o PDF devem preservar a mesma distinção.

## Critérios de aceite e reversão

1. No Windows de homologação, validar o Setup limpo e a atualização mantendo dados. Rodar simulação, conferência, aplicação sintética, erro e retomada para os dois perfis. Verificar chamadas por rota, versão, recibos, plano e estado antes e depois. Testar a primeira parte da carga e a revisão alterada. Proteger as configurações e o XLSX local.
2. Em banco isolado, comparar a mesma revisão antes e depois de instalar a visão e o leitor compatíveis. Conferir duplicata, conflito, pedido pendente e taxa ausente. Nunca substituir a última revisão válida para disfarçar uma leitura parcial.
3. No código integral da Central, comparar Vendas, Curva ABC, Produtos, Meus clientes e Pedidos dos clientes no mesmo ambiente, segmento, revisão e período. Validar produtos + frete = faturamento, comprador distinto, pedido cancelado, identidade, paginação, impressão e troca de revisão. Marcar cobertura e divergências separadamente.
4. Para filas, medir saldo inicial, novas pendências, resoluções com recibo, saldo final, recorrência e idade. Manter as unidades separadas. Uma página, uma leitura, uma tentativa e um pedido são contagens diferentes. Verificar a origem de falhas de rede, aplicação e banco por etapa.
5. Em reversão, interromper apenas o componente em teste. Restaurar o programa com backup privado e os executáveis da versão anterior. Restaurar a definição anterior da visão e a imagem do leitor juntas. Para Hub e Central, conferir o digest anterior e a saúde de cada serviço. Preservar dados, recibos, filas e checkpoints. Reconciliar qualquer gravação de resultado incerto antes de repetir.

**Responsabilidade operacional.** A trava local do Noturno e a lista de revisões pendentes do publicador não demonstram exclusão mútua com a nuvem. Manter um escritor por segmento. Antes de passar o controle, comprovar Windows e worker no mesmo coordenador nos dois sentidos, incluindo expiração, retomada e liberação pelo proprietário. Não usar a disponibilidade da conexão como autorização para executar.
