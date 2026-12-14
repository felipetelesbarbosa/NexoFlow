# Histórico paginado — homologação do Hub

O marco Windows foi validado antes desta implementação. A rota/envelope agora são conhecidos: `GET /api/Delivery/pedidos/{segmento}` com período, página e limite ajustável. O módulo puro `app/order_history.py` é compartilhado, incluindo dinheiro em centavos, identidade oficial, paginação, status, itens, calendário e regras de LTV. `OrderEvidence` não recebe CPF artificial para aprovar compras históricas.

## API interna

`POST /tarefas/historico`, autenticado com a chave do próprio segmento:

```json
{"segmento":"PET","origem":"n8n","chave":"historico-hml-001","inicio":"2026-11-01","fim":"2026-11-06","limite":100,"max_paginas":2,"modo":"historica","reiniciar":false,"quantidade_sintetica":205}
```

A resposta é 202 e informa a tarefa persistida. Consulte as rotas existentes `/tarefas/{id}`, `/resultado` e `/erros`. Nenhum segredo, URL de destino ou pedido comercial é aceito no corpo. `quantidade_sintetica` é exclusivo da fixture de homologação, limitado a 1.200 registros; **não é limite da API comercial**. `limite` aceita de 1 a 500, conforme validação oficial FARMA; o mesmo contrato é imposto pela API interna e pelo módulo compartilhado.

Com 205 registros/limite 100/orçamento duas páginas, a primeira tarefa termina parcial com 200. Uma nova chave, mesmos parâmetros de janela e `reiniciar=false`, retoma na página 3 e fecha em 205. Repetir a mesma chave é idempotente. Alterar parâmetros da mesma chave retorna 409. `reiniciar=true` reabre explicitamente a faixa, mantendo os fatos deduplicados. Trocar limite usa outra chave de cursor e começa na página 1.

Cada tarefa tem uma geração própria. Quando a leitura falha temporariamente e a reserva do segmento é liberada, outra tarefa da mesma janela pode executar com seu próprio cursor. A primeira conserva a geração e os recibos já confirmados. Na volta, antes de consultar a fonte, o worker confere todos os recibos, inclusive os das páginas herdadas. Se houver divergência, a retomada é bloqueada e os checkpoints ficam preservados para revisão.

Uma nova tarefa pode continuar a paginação de uma tarefa parcial encerrada antes da nova solicitação. A janela, o limite e a quantidade da fonte sintética precisam coincidir. A etapa zero identifica a geração de origem em `geracao_base`. A reconciliação de uma janela já extraída sem pendências pode dispensar nova consulta. O resultado informa `geracao` e `paginas_confirmadas` da tarefa, separando as páginas desta execução do total de pedidos da janela.

Antes de copiar o cursor, o Hub confere a última leitura encerrada antes da solicitação e cada geração que forneceu páginas, até a leitura da página 1. Uma tarefa em falha ou revisão que não confirmou nenhuma página mantém a leitura anterior como referência. A conferência e a cópia usam a mesma transação PostgreSQL em `REPEATABLE READ`. A sequência dos recibos, os IDs por página, os totais, o cursor e o estado final precisam concordar com a janela e o resultado de cada tarefa.

Cada página confirmada grava em `ids_sha256` o SHA-256 da geração, do número da página e da lista ordenada de IDs oficiais. A conferência exige a presença do registro de cada chave, a correspondência do segmento e do titular e a emissão dentro da janela. Marcadores pendentes ou ignorados podem ainda não ter data. Valores reconciliados podem mudar sem alterar a identidade da página.

A etapa zero guarda o SHA-256 dos pares ID e página copiados em `ids_base_sha256`. O campo `controle_sha256` cobre a decisão de reinício e os demais campos da etapa zero. A retomada da própria tarefa confere sua cópia com esses comprovantes, mesmo que a origem mude depois. Antes de avançar e de fechar, o worker volta a conferir a cópia e as páginas recebidas. A verificação final, a apuração da janela, o saldo do segmento e a gravação do resultado compartilham uma transação. O GET continua fora dela.

Se faltar prova, inclusive em recibos anteriores sem essas assinaturas, uma nova tarefa lê desde a página 1 com `geracao_base` nula. A tarefa anterior conserva seus recibos. A página zero reúne as pendências de todas as gerações do segmento com mesmo início e fim, independentemente do limite ou da ordem de conclusão. Só a confirmação do ID pela fonte pode dar baixa. Um conflito de emissão mantém a chave recebida e a pendência na retomada, sem atribuir o valor da venda a outra janela.

O modo incremental exige a faixa de hoje até D−20 em America/Belem, reconsulta janelas concluídas e retoma as incompletas. Datas arbitrárias são recusadas nesse modo.

O worker desta fase usa exclusivamente `SyntheticHistorySource`, com `httpx.MockTransport`, GET e query serializados para domínio `.invalid`; zero chamadas comerciais. A interface `get_pedidos_history(query,page)` é compatível com o cliente Windows. A futura conexão comercial requer injeção do cliente/credenciais por segmento e homologação de rede; não está ativada. A lógica de validação financeira e de paginação não é duplicada no n8n.

## Persistência e retomada

A migração `002_up.sql` adiciona tipo/parâmetros às tarefas e tabelas `historico_janelas`, `historico_recebidos`, `historico_pedidos`, `historico_pendencias`, `historico_revisoes`, `historico_ltv`. Itens mínimos são persistidos dentro do JSON normalizado do pedido, preservando seus IDs; não há endereços ou observações. Chaves incluem segmento. Cada página, revisão, LTV dos clientes afetados e checkpoint são uma transação PostgreSQL.

O worker valida proprietário/lease sob lock antes de gravar. Worker antigo é recusado. Crash após página confirmada retoma da próxima; falha antes do commit não deixa faturamento nem cursor parcial. A extração só fecha quando IDs únicos recebidos coincidem com o total declarado, antes de excluir cancelados. A tabela `hub.cobertura` continua `incompleta` para cobertura **temporal**, mesmo quando a extração do envelope termina: inclusividade da data final ainda não foi demonstrada.

Pedidos oficiais sem Weni integram LTV por `codCliente`. Não inventar contato, CPF, Opt-In ou anúncio. O índice puro de vínculo Weni está disponível para a futura fase cadastral; não há leitura nem escrita comercial Weni no worker sintético. As regras de valor/cancelamento seguem o Windows. Cancelamento antigo requer reconciliação explícita; omissões ou dados inválidos preservam fato anterior e registram pendência.

## Vínculo de cliente e recibo por janela

Se a primeira leitura deixar o pedido pendente por falta de `codCliente`, uma releitura oficial válida no mesmo segmento pode preencher esse vínculo. O Hub grava `cliente_id`, documento JSON, revisão e LTV e baixa a pendência na mesma transação da página. A repetição da leitura mantém uma única venda. Uma mudança entre dois clientes identificados gera `CLIENTE_OFICIAL_CONFLITANTE` e preserva o vínculo anterior para revisão. A consulta à fonte ocorre antes da transação de gravação.

No recibo, `pedidos_validos`, `clientes_oficiais`, `faturamento_centavos`, `avisos_frete` e `pendencias` correspondem aos IDs recebidos na janela, inclusive nas páginas já confirmadas em tentativas anteriores. O faturamento usa os valores reconciliados disponíveis ao apurar o resultado. Uma revisão durante a espera pode alterar o valor de um pedido já recebido. O objeto `saldo_segmento` apresenta os mesmos indicadores acumulados no segmento. Uma janela sem pendências próprias pode concluir com pendências antigas ainda abertas. Uma releitura vazia conserva os vínculos pendentes de leituras anteriores.

## Executar e verificar

Use os comandos Docker e os segredos temporários do [guia do Hub](README.md). O helper `hub/tests/run_docker_hml.py --build --pytest` inclui os testes históricos, API HTTP real no contêiner, worker real e PostgreSQL 18.6. Após reinício dos serviços, confere a tarefa e os resultados persistidos. Nenhuma porta pública ou infraestrutura existente é alterada.

A instalação de versão 1 do schema é testada, recebe uma tarefa normal e migra para 2 sem perdê-la. A reversão recusa dados históricos/tarefas existentes. Rollback de aplicação: parar somente API/worker de homologação e preservar volume/banco; não tentar rodar um binário de schema 1 sobre schema 2. Restaurar backup em banco temporário separado para voltar ao schema anterior. `002_down.sql` só é aplicável em ambiente de homologação sem histórico; não executar sobre banco de produção.

O workflow `n8n/historico-homologacao.json` fica inativo, manual e com credencial Header Auth a configurar. Não importar/ativar automaticamente no n8n da VPS. Os locks PostgreSQL continuam sem coordenação com Windows; escrita comercial do Hub segue bloqueada.

## Compatibilidade da auditoria Windows

A auditoria da primeira carga FARMA corrige escopos/apresentação e adiciona ledger local de recebimentos no Windows. Não altera `order_history.py`, a paginação, a normalização financeira ou o LTV compartilhados. O Hub conserva o contrato e seus testes PostgreSQL; métricas legadas `clientes_oficiais` representam compradores distintos, não total cadastral da API. Não houve deploy nem escrita comercial.

## Contrato de calendário 1.5.18

Data final civil é serializada com `23:59:59.999999`, enquanto data-hora explícita é preservada. O transporte sintético valida essa serialização. A chave muda para impedir reaproveitamento de cobertura antiga à meia-noite. Tarefa antiga interrompida com checkpoint de outra política é recusada antes de novas páginas: criar tarefa de homologação com nova chave, preservando a anterior. Não reescrever checkpoints para forçar retomada. Posições de itens idênticos são preservadas, como no Windows; reordenação não é mudança financeira.

Os GETs comerciais de evidência foram executados somente no diagnóstico privado Windows/FARMA, fora do worker. O Hub continua exclusivamente sintético, sem implantação na VPS. O Work deve homologar o SHA do release Windows 1.5.18 no ambiente isolado e só então preparar atualização dos serviços. Não ativar fontes comerciais.

A regra aprovada de frete no histórico mantém a compra com divergência isolada: frete financeiro do cabeçalho e lançamentos técnicos divergentes apenas como aviso persistido/contabilizado. O Hub aplica o mesmo digest financeiro e não reabre fechamento por metadados de frete/avisos. Demais guardas financeiras e estados continuam preservados. Sem deploy ou escrita comercial.

### Emissão e titular em conflito na mesma leitura

Quando o mesmo pedido chega com outra emissão e outro cliente, o motivo persistido é `EMISSAO_CONFLITANTE+CLIENTE_OFICIAL_CONFLITANTE`. O recibo registra uma pendência e soma um caso a cada contador, `conflitos_emissao` e `conflitos_titular`. Não some os dois contadores para obter a fila. O titular e o valor originais ficam preservados. Uma emissão original fora da janela não compõe seu faturamento, mesmo na retomada. Uma leitura oficial coerente pode resolver a pendência sem duplicar o pedido.

Manter o esquema 009. Não reclassificar automaticamente comprovantes antigos somente com conflito de titular. Se faltar prova íntegra, reler em nova tarefa desde a primeira página. Antes de reverter, comprovar em cópia que o leitor anterior respeita o motivo combinado e não reaproveita valores de outra janela.
