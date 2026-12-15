# Incremental FARMA de homologação

A árvore de manutenção já converte erros conhecidos de fonte em recibo parcial. Esta revisão protege a reentrega do mesmo ID e a resposta perdida após gravação. A consulta de recibo exige escopo de homologação, identidade e fase coincidentes. Duplicidade, falha de banco e falha interna continuam como erro técnico. Uma nova tentativa da fonte exige outro ID. Não gravar texto da exceção.

Para o serviço antigo com SHA-256 de hybrid_service.py igual a 75d6c5d58bee6cda773523ba436da0821aa69e76ac3d439d35c9a5296a30fd03, use exclusivamente a adaptação de arquivo isolado do pacote de 14/12, em cópia. Preserve o módulo de reconciliação instalado e confira a assinatura de save_receipt e os campos de recibos_n8n. A causa da ocorrência natural não foi identificada.

Execute os testes test_hybrid_receipt_hml.py e test_hybrid_reconciliation.py sem rede e com banco descartável. Prove consulta por ID, falha parcial sem baixa, repetição com UUID único e nova rodada com outro ID. Confirme a escrita do resumo no volume de homologação. Para reverter, volte à imagem reservada com a mesma fila e os recibos preservados. Não aplicar à Conciliação de produção ou ao Histórico.

O teste de falha na exportação produz HTTP 503 depois do commit SQLite. Confere o único recibo via GET, reabre a aplicação no mesmo volume e repete o POST com o mesmo ID. O resumo deve reaparecer com o UUID original, sem outra consulta à fonte. Só o ID seguinte inicia nova leitura. Um 503 sem recibo confirmado exige diagnóstico separado. A resposta HTTP sozinha não comprova o commit nem a causa da ocorrência real.

## Correlação técnica por execução

O logger `uvicorn.error.nexoflow.hibrido.incremental` emite JSON apenas para o Incremental HML. Consulte pelo campo `execucao_n8n` e pelo evento `farma_incremental_hml`. O evento inclui etapa, duração monotônica em ms, classe de falha e presença do recibo na consulta SQLite. A ausência é `false`. Uma verificação indisponível ou execução sem ID resulta em `null`. A classe usa valores fixos e não inclui mensagem, cabeçalho, payload ou traceback. O contrato HTTP permanece igual.

`consulta_origem`, `persistencia_recibo` e `exportacao_resumo` distinguem leitura, transação e geração do arquivo. A presença em uma falha usa consulta independente em modo somente leitura. Em 14/12, o volume HML ainda tinha zero recibos para #36963 e um parcial para #37107. A instrumentação não recupera a etapa exata da falha histórica. Consulte o recibo antes de decidir pelo reenvio após uma resposta perdida.

O teste de persistência interrompe a inserção do vínculo n8n dentro da transação e exige que nem o recibo nem o vínculo sobrevivam. A reentrega após commit exige o mesmo UUID e resumo recuperado, sem abrir nova consulta. Não copie a árvore de manutenção sobre a imagem instalada. No ensaio da versão instalada, preserve o contrato e a lógica do módulo montado, aplique somente a adaptação específica e mantenha a rede desligada.

## Aceite e porte para produção

A referência HML `b4531e0` foi portada sobre os dois módulos que estavam instalados. Em 14/12/2026 às 14h25min31 (Belém), a reentrega autorizada de #38871 conservou um recibo, o UUID e o resumo. O evento registrou consulta do recibo e exportação. Nenhuma etapa de fonte foi iniciada. Foi mantida a imagem de base e, na composição, só mudaram as três montagens de código em leitura.

A candidata de produção faz a consulta do recibo no escopo `producao` antes de importar a coleta ou abrir as fontes. Assim como em HML, a retomada após erro de origem consulta o recibo uma segunda vez. A exportação permanece serializada pela trava do resumo. A coleta e o Histórico mantêm suas rotinas. O evento de produção é `farma_incremental_prod`, com os mesmos campos de diagnóstico e o ambiente explícito.

Antes de trocar, confirme o SHA dos módulos ativos e os vínculos do serviço, inclusive a montagem de Chats em leitura e os dois volumes persistentes. Confira que o banco não tem recibos incrementais duplicados pelo mesmo ID. Preserve imagem, composição e arquivos privados. Compare em SQLite descartável a reentrega após 503 posterior ao commit, com registro de quantas vezes as fontes ou a importação foram abertas. Na implantação, selecione somente o serviço autorizado. Em caso de falha, restaure a composição anterior no mesmo volume e confira a leitura do recibo original. Nunca restaure um SQLite mais antigo sobre recibos já publicados.

### Rotação de consultas indisponíveis no módulo legado HML

Em 15/12, o primeiro erro de origem interrompia a leitura das outras 15 posições em um lote de 16. O adaptador rotacao_incremental_hml.py exige o hash específico de homologação. Alterna a precedência entre atendimentos novos e releituras usando a contagem de recibos incrementais persistidos. A seleção circular preserva o limite do lote. A reentrega do mesmo ID continua protegida pelo recibo. Uma alteração no conjunto de pendências pode mudar a ordem. O retorno usa o arquivo reservado e o mesmo volume. Produção já mantém a hora da tentativa em incremental_releituras.
