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

## Verificações complementares após a leitura do plano

- **A06 e A16.** O Windows rejeita páginas incompletas, URLs incompatíveis e cursores repetidos. Confere mudanças de grupo e campos no contato pelo UUID antes de repetir uma operação inconclusiva. Conferir campos ausentes, resposta perdida e visibilidade atrasada. O caso de admissão incerta da Recompra continua sem repetição automática. A revisão de texto é mascarada. Proteja o JSON de aplicação em diretório privado e confira permissões por perfil.
- **A07 e A13.** No vínculo histórico de CPF inválido coincidente, conferir nome completo e telefone com DDD ou e-mail inequívoco. Um comprador oficial pode sustentar faturamento sem vínculo Weni. O enriquecimento de titular vazio exige a confirmação oficial. Trocar um titular já preenchido segue em revisão. No Hub, o recibo distingue a janela de leitura do saldo acumulado. Testar falha e reversão antes da confirmação.
- **A08 e A11.** Produto ilegível não pode virar venda apenas pelo frete. Registrar divergência do cabeçalho sem trocar a fonte aprovada. A repetição do mesmo valor em campos compatíveis do BI não implica somá-los. O fechamento observa pedidos emitidos e separa concluídos e pendentes de pagamento. Sem evento oficial de liquidação, o valor pago permanece indisponível.
- **CAC do período no Delivery.** Usar o investimento elegível dividido por compradores distintos com pedido atribuído aos anúncios do recorte, inclusive recorrentes. Uma primeira compra orgânica no mês não elimina um pedido posterior atribuído. Confirmar a data do clique no fuso da conta Meta e até 168 horas para a compra. O CPA conta pedidos, o ROAS usa a receita atribuída sobre o mesmo investimento. O CAC de aquisição histórica, quando apurado, é outro indicador. A implementação integral do painel depende da reconciliação de versões descrita acima.
- **A09 e A14.** Conferir os trabalhos independentes de tipagem e lint, dependências, integração e Chromium na mesma revisão. O seletor de fila do Hub de referência alterna a preferência conforme o último início persistido. Exercitar um e dois trabalhadores, indisponibilidade temporária e retomada. O sincronizador externo do histórico de execuções do n8n precisa ser identificado no ambiente operacional.
- **A19.** No histórico, o comando de vínculo consome o iterador de contatos e adota observações ainda ausentes usando o índice de segmento e pedido. O Hub de referência recalcula o LTV dos titulares afetados em lote. No ensaio de 500 pedidos novos com clientes distintos, as chamadas SQL do registro de uma página passaram de 3.514 para 2.516, incluindo o recálculo de LTV de 1.000 para 2. Todas as 500 vendas e os 4.000.000 de centavos foram preservados. Repetir com a versão integral antes de estimar ganho na operação.

O diretório de Operações tem verificadores separados para inventário de pendências, totais das telas, sinais por camada e recibos de reversão. Uma comparação local não atesta os serviços em execução. Registrar o ambiente de cada ensaio, preservando apenas resultados agregados.

## Regressões do retorno operacional de 13/12

O segundo corte substitui a candidata inicial para os testes abaixo. Antes de qualquer troca, conferir o SHA dos testes, o código existente no alvo e o caminho de reversão. Não misturar arquivos de revisão ou ZIPs de duas compilações 1.5.66.

### Vendas e impressão

O componente `RelatorioVendas` usa o relatório já lido e não consulta outra revisão ao imprimir. A página de referência permanece restrita à sua rota FARMA de homologação. Para integrar no código completo, passar o ambiente e o segmento da sessão autorizada, com a resposta do respectivo leitor normalizada e conferida por `lerVendas`. Preservar a autenticação e o vínculo do banco. Para PET, o adaptador deve identificar o leitor como `postgresql_pet`, usar a revisão original, por exemplo `incremental:1234`, e passar versão nula. Esses são campos do modelo de apresentação. Não são prova de cobertura por si sós. Não inventar um UUID, um horário de leitura ou um expediente por dia da semana.

- O SVG mantém um único sistema de coordenadas no papel. Uma data com movimento mostra o valor e a linha do dia. Um intervalo sem leitura omite o gráfico e mantém os indicadores em análise. Zero requer leitura completa. As lacunas interrompem a linha.
- O cabeçalho da tabela identifica marca, ambiente, período e revisão nas folhas de continuação. A síntese e os dados diários devem fechar em centavos. O relatório usa A4 com 16 mm laterais. Conferir também a opção de impressão completa na versão que efetivamente oferece as outras abas.
- Para reproduzir, na pasta hub/central-web, executar `npm run build` e `npm run test:browser -- pdf-vendas`. A variável opcional `NF_PDF_TEST_DIR` conserva os PDFs sintéticos do ensaio. Conferir o texto e a escala na saída física. O teste não cria rotas, não dá acesso ao segundo segmento e não prova a versão instalada.

### Histórico e gravações

- A retomada da fila do Hub de referência preserva a tarefa e o último cursor quando o GET sofre erro transitório de rede, 408, 429 ou 5xx. A espera usa a política existente e respeita Retry-After. O limite de tentativas e a trava de posse permanecem em vigor. Nenhuma outra rotina recebe essa política automaticamente.
- A extração de uma janela e a resolução de cada pedido são independentes. Testar uma janela com pendência cuja paginação já terminou e outra íntegra. A ausência de resposta ou de um pedido na releitura não comprova resolução.
- Uma revisão Weni sem par íntegro requer nova prévia. Preservar versões privadas. Simular falha do relatório, queda antes da ativação, perda de integridade e escrita concorrente. Não liberar a aplicação pelas cópias antigas. Conferir permissões da estação e a operação do perfil instalado antes de qualquer aplicação acompanhada.

### CAC do período

O produtor e a consulta de atribuição v2 trabalham em conjunto. Compradores distintos com pedido atribuído entram mesmo após uma venda orgânica. Preservar o dia do clique no fuso da conta, comprar após a abertura e até 168 horas inclusivas do clique, inclusive em conversa direta e virada de mês. A base legada sem essa evidência permanece em conferência. Não sobrescrever uma revisão READY. O leitor da Central da linha do PR 44 tem uma candidata independente. A implantação exige comparar os dois contratos e a origem do painel ativo, preservando o leitor anterior até o aceite.

## Conferência adicional após o corte das 16h00 de Belém

O retorno operacional de 13/12 separa a restauração dos dados da reversão do serviço. A restauração de três bancos PostgreSQL e três bancos SQLite em isolamento foi informada como aprovada no escopo ensaiado. Ainda falta a imagem anterior elegível para o ciclo de ida e volta. O inventário reportou correspondência de 28 entre 153 arquivos e nenhuma revisão integral. Um arquivo sem correspondência pode ser um produto do build ou uma versão de suporte. Confirmar a origem de cada componente antes de portar as alterações.

| Componente | Conferência da candidata em isolamento |
| --- | --- |
| Esquema do Hub | Seguir a [conferência em leitura](../../../hub/README.md) com as migrações 001 a 009. Comparar a assinatura da visão com o banco de referência da mesma versão de PostgreSQL. Não repetir DDL em base 009 nem regredir uma base mais nova. |
| Histórico | Executar [tarefas concorrentes](../../../hub/tests/test_history_generation.py) nos dois segmentos. Após erro nas páginas 1 e 2, deixar a segunda tarefa avançar e retomar a primeira. Conferir a geração, o recibo e o total de cada tarefa. Um cursor antigo sem origem comprovada exige nova leitura segregada. |
| CAC | Usar no mesmo ambiente o produtor deste PR e o [leitor do PR 54](https://github.com/felipetelesbarbosa/NexoFlow/pull/54). Mesma geração e conjunto de pedidos no resumo e nas buscas. Testar reentrega idêntica, conflito de anúncio, ausência de chave e sobreposição de revisões. Uma nova evidência precisa de uma coleta íntegra. Nunca inventar chaves para a READY vigente. |
| Vendas | Conferir zero pedidos com R$ 5,00 de frete, dia vazio sem leitura, dia concluído sem vendas e movimento parcial. Repetir na Web instalada em cópia privada, com os relatórios completos dos dois segmentos e em aparelho físico. |
| Pets | Para os dois repasses do Noturno, usar o [procedimento de migração do PR 53](https://github.com/felipetelesbarbosa/NexoFlow/pull/53) numa cópia isolada. As posições da fila de pedidos e os atendimentos em revisão são unidades diferentes. |

Preservar o escritor atual, a última READY, os marcos de retomada e as versões de serviço. Validar admissão e exclusão da Recompra separadamente em ensaio controlado. A ausência de recibo final não autoriza reaplicação. A passagem de um teste sintético ou de uma execução técnica do n8n não encerra um saldo comercial.

### Retenção privada de revisões do Windows

Cada prévia usa o próprio diretório protegido. O arquivo operacional e seus hashes continuam sendo a referência para o uso comercial. O novo controle temporário só serve para distinguir uma queda antes da troca do JSON de uma queda depois da troca. O controle não aprova planos. Na recuperação, uma marca privada registra a situação e a assinatura da cópia inativa. A revisão Delivery arquivada explicitamente recebe cópias protegidas antes de escrever seu conteúdo.

Na instalação segregada, use o Python do NexoFlow, dentro da pasta de instalação, com o perfil de teste selecionado. Passe o caminho do JSON da revisão a conferir em diretório existente. O inventário toma a mesma trava local por instantes e devolve somente contagens. Não faz recuperação, nem chama a Weni.

```powershell
& '.\.venv\Scripts\python.exe' -B -c "import sys, pathlib; sys.path.insert(0, 'app'); import weni_update; print(weni_update.inventory_review_versions(pathlib.Path(sys.argv[1])))" $CaminhoJsonDaRevisao
```

- `ativa` corresponde ao JSON operacional. `arquivada` identifica a cópia no arquivo Delivery. Para verificar um arquivo histórico, informe o próprio JSON arquivado.
- `recuperacao_pendente` indica a existência da pasta temporária. Não some esse sinal à quantidade de revisões. No próximo acesso regular, a recuperação confere a versão em uso.
- `preparo_interrompido` identifica o preparo não ativado e `substituida` identifica a versão que a queda deixou após a troca. Sem prova, inclusive para revisões anteriores, o diagnóstico devolve `sem_classificacao`. Uma classificação não substitui a verificação de integridade do plano.
- Manter privadas as cópias interrompidas, arquivadas ou sem classificação até decisão de retenção da operação. Nenhum descarte por data, ausência de marcador ou comparação de nomes. A substituição normal continua recolhendo somente a cópia técnica anterior comprovada. Não arquivar o diretório em repositório ou comprovante de teste.

Interromper antes e depois da troca, com e sem deduplicação, em ambos os perfis. Conferir o par, o inventário após mais três publicações sintéticas e a negação de leitura por uma segunda conta. Confirmar as pastas temporárias, definitivas e do arquivo Delivery.

### Identificação de compradores

Na atribuição, cada pacote contém a quantidade de chaves distintas de pedido antes do filtro de cliques. Divergência ou ausência do controle exige cobertura parcial. Se apenas o comprador estiver ausente e os demais dados sustentarem o vínculo, preservar pedido, receita e CPA. Deixar o CAC e a quantidade de compradores em análise. Um pedido sem vínculo válido continua pendente. Para pesquisar, usar a mesma revisão, o mesmo contrato de evidências e o mesmo mapa de identidades do resumo.

## Reteste do corte de 19h42 de Belém

O parecer do Work de 13/12 refere-se à revisão `51ea3f45` deste PR. O próximo aceite é por serviço, em cópias privadas. Preserve os comprovantes anteriores. Os erros reproduzidos com massa sintética não demonstram perda de vendas em produção.

| Componente | Contraprova para a revisão seguinte |
| --- | --- |
| [Histórico](../../../hub/HISTORICO.md) | Alterar ou remover um ID recebido, deslocar o pedido para outra janela e trocar o cursor na retomada. Comparar os totais de cada janela separadamente. Uma falha anterior à página 1 não pode apagar um vínculo pendente. |
| [Windows e publicador](../../NOTURNO.md) | Apresentar na sexta etapa a última READY de outro ciclo, inclusive quando não há revisões em escrita. Alterar a completude do manifesto, o perfil ou a finalidade. Bloquear a Recompra e preservar o comprovante. Testar a perda de resposta com o comprovante correto. |
| Anúncios FarmaLíder | Usar o produtor e as funções desta revisão com o leitor do [PR 54](https://github.com/felipetelesbarbosa/NexoFlow/pull/54). Uma abertura anterior a qualquer clique possível nos dois fusos deixa o vínculo pendente. Na mesma conta e data, simular duas linhas sem identificação e outra válida. Manter o investimento comprovado e comparar a venda no resumo e nas três buscas. Gastos ambíguos deixam os custos e o retorno em análise. |
| Vendas e Produtos | Trocar a versão mantendo o UUID durante a preparação da impressão. Conferir o cancelamento. No leitor de Produtos do PR 54, testar item pago, gratuito e incompleto antes e depois da meia-noite de Belém. |
| [Pets Líder](https://github.com/felipetelesbarbosa/NexoFlow/pull/53) | Verificar posições e titulares contra a origem, os repasses consumidos e a integridade da geração. O ensaio requer o executor e o processo de atribuição efetivamente usados. |
| [Operações](https://github.com/felipetelesbarbosa/NexoFlow-Operacoes/pull/3) | Reabrir o corte anterior se falhar a comparação integral. Vincular as seis provas de retorno ao cadastro inicial e às execuções certas no mesmo ambiente. |

### Limites de integração

A equivalência dos 73 arquivos estáticos informada pelo Work permite comparar o último ajuste no JavaScript. Ainda é preciso reproduzir a Web por compilação limpa e portar cada alteração na árvore completa das onze seções. Use o PostgreSQL privado como único destino, incluindo as APIs com nome técnico `datastudio`. Em falha, mantenha a última revisão comprovada e o estado de retomada. Não reative Google Sheets, Looker Studio ou Apps Script durante instalação, teste ou reversão. A importação de XLSX local da Weni permanece compatível.

Mantenha a distribuição vigente e um escritor por segmento. Antes de promover, confirme a elegibilidade de uma versão anterior, suas montagens, a compatibilidade dos estados gravados e o ensaio completo de retorno. A referência para a instalação do Windows é o artefato do SHA exato da CI, com os hashes conferidos, em estação física segregada.
