# Operação da conciliação FarmaLíder

As simulações aprovadas liberam a instalação. O primeiro disparo pode terminar sem pedidos ou contatos elegíveis. A conferência da próxima ocorrência real segue como acompanhamento.

1. Leia o repasse privado da VPS em `/srv/nexoflow/central-hml/datalake-7650bc7b/private/HANDOFF_ACEITE_PR27_29NOV.md`. Confira a READY e as imagens em execução e preserve o webhook atual. Prepare um checkout separado e construa somente a imagem do Hub conforme o Dockerfile existente.
2. Antes de habilitar qualquer criação no Hub, pare e drene as rotinas Windows que podem criar contatos FARMA. Para rodá-las simultaneamente depois, instale a versão com esta mudança em **todas** as máquinas habilitadas e configure `FARMA_CRIACAO_CONTATOS_NO_HUB = True` no perfil FARMA de cada instalação. Confira o bloqueio antes de liberar qualquer agenda Windows. Máquinas com builds anteriores precisam permanecer paradas para essa operação. A alternativa operacional é retirar previamente sua capacidade de criar na Weni. O arquivo privado montado em `DATALAKE_PROD_OWNER_DIR/owner` deve conter `hub` somente após essa transferência de responsabilidade. O Hub relê o arquivo antes de cada criação. Esse mecanismo é exclusão por responsável único e depende de retirar a escrita de clientes Windows antigos antes do corte.
3. Configure `hub/compose.transferencias-farma-prod.yaml` com volume exclusivo de produção, rede privada do n8n e proxy privado com alias `farma-fontes-egress`. Configure o receptor comercial já validado com o alias privado `weni-eventos-producao` e valide que usa o banco de produção FARMA. A leitura e a criação Weni podem reutilizar a mesma credencial Flows da organização Delivery FarmaLíder, conforme autorização de Felipe em 29/11/2026. As duas referências de arquivo privado podem apontar para a mesma credencial. O cliente de criação confirma a organização de destino; o coletor permanece somente leitura. Não reutilize a credencial comercial no laboratório de outro projeto, nem nos tokens de autenticação interna do n8n ou de outros serviços. O token compartilhado não amplia as rotas de escrita da automação: o fluxo de conciliação aprovado somente cria contatos elegíveis, sem atualizações ou exclusões automáticas. Suba somente os dois serviços do novo Compose, em projeto exclusivo.
4. Importe os dois workflows de produção ainda inativos. Vincule credenciais internas distintas, associe os fluxos ao tratamento operacional de erros já autorizado e teste por disparo manual. Ative o coletor a cada cinco minutos e a conciliação a cada 30 minutos. O volume guarda os recibos da coleta, o avanço da agenda e as tentativas de criação em estado incerto. Nenhum retorno bruto deve ser salvo no n8n.
5. Confira horários em Belém, o resultado do primeiro disparo, o avanço da agenda, a ausência de duplicidades e os alertas. Mantenha o webhook anterior até confirmar a rota nova. Nas duas rotas, compare UUID e horário do mesmo ticket antes de retirar o emissor antigo. Preserve o consumidor compartilhado dos recibos.
6. Se houver HTTP 429 na FarmaLíder, o coletor de conciliação registra o `Retry-After` e respeita a pausa mesmo após reiniciar. Se houver timeout ou uma página falhar, a execução devolve erro e conserva o último recorte registrado. O próximo disparo relê o intervalo, refazendo a sequência histórico, diretório, Weni. O snapshot financeiro fica em memória e a publicação READY é independente. Respostas incertas de criação exigem releitura do destino. As contagens são agregadas.
7. Para reverter, desative os dois workflows novos, retire o arquivo `owner`, aguarde as execuções e interrompa apenas os serviços novos. Preserve o volume e os recibos. Antes de devolver a criação ao Windows, confirme o estado das tentativas pendentes por leitura na Weni e só depois restaure a responsabilidade Windows. O webhook anterior pode continuar recebendo durante todo o procedimento.

## Conferência de um disparo da agenda

O nó HTTP encaminha o ID de execução do próprio n8n no cabeçalho opcional `X-N8N-Execution-Id`. Ao atualizar um workflow existente, aplique o cabeçalho ao nó atual e preserve seu ID, sua credencial, seu tratador de erros e a agenda única. Após a autenticação e a aquisição da trava, o serviço gera um UUID de recibo e grava o recorte e o horário no arquivo `recibos-conciliacao.sqlite3` do volume privado. O corpo da resposta bem-sucedida e o cabeçalho `X-NexoFlow-Recibo` em falhas de execução permitem localizar a tentativa. Requisições sem o cabeçalho do n8n continuam aceitas.

Abra o arquivo existente em leitura (`sqlite3 -readonly`) e consulte os recibos recentes com:

```sql
SELECT execucao_n8n, recibo, inicio, fim, iniciado, corte, finalizado,
       estado, etapa, motivo, http_origem, pedidos_validos, contatos_criados,
       recorte_confirmado
FROM execucoes ORDER BY rowid DESC LIMIT 10;
```

`iniciado` e `finalizado` incluem o fuso de Belém. O corte UTC é fixado antes da leitura e gravado no recibo. Se a leitura falhar antes de retornar o resultado, as contagens ficam nulas. `recorte_confirmado = 1` identifica o recorte processado até o checkpoint da agenda, inclusive quando a cobertura da origem ficou parcial. Uma interrupção abrupta deixa o recibo em execução até a próxima aquisição da trava, quando passa a interrompido. O marcador de recorte pendente permanece disponível para retomada. Os recibos começam na instalação desta versão.

## Fila incremental de leitura do histórico FARMA (30/11/2026)

O fornecedor informou migração SQL Server → PostgreSQL. Os ensaios privados
confirmaram timeouts intermitentes e HTTP 500 em páginas específicas, inclusive
com limite 1. Não houve alteração de rotas no Swagger. O candidato adiciona
`HUB_FARMA_HISTORY_QUEUE_ENABLED=true` somente na conciliação autorizada.
A mesma agenda do n8n de 30 minutos chama a fila antes da conciliação existente.
O SQLite privado `historico-fila.sqlite3` guarda janelas horárias fechadas,
páginas, registros normalizados, contagens e recibos. Novas janelas entram
mesmo se as antigas falharem; páginas posteriores continuam quando o total da
origem é conhecido. HTTP 5xx com limite >1 gera nova coleta com limite 1 sem
misturar gerações; discrepâncias de total/IDs exigem nova geração. Falhas usam
espera de 30 min a 6h, orçamento de 8 chamadas/120s e o Retry-After existente.
Somente a mensagem oficial de ausência na primeira página permite aceitar
404 como vazio; demais 404 são pendências.

As janelas são observações, não um snapshot atômico da API. Nenhuma READY,
publicação financeira, contato ou admissão é gerada pela fila. A conciliação
legada continua exigindo a leitura integral do recorte e suas travas. Se a
leitura histórica falhar mas houver recibo da fila, a resposta/recibo fica
`parcial` com recorte não confirmado; falhas de criação incerta permanecem 503.
O arquivo de progresso anterior permanece. A reconciliação e o Noturno
comercial deverão consumir recortes integralmente revalidados no mesmo corte;
esta entrega não libera a agenda Windows, Recompra nem Anúncios. Reversão:
retirar a variável e voltar a imagem anterior do serviço de conciliação,
preservando volume, SQLite, recibos e workflow. Não destruir os dados.

## Candidata para leitura integral do cadastro

O cliente de conciliação passa a receber a resposta de `clientes/FARMA` como uma sequência JSON de cadastros. A sessão mantém o mesmo proxy privado, TLS verificado, host, porta e rota GET autorizados. O leitor limita a resposta a 256 MiB e seis minutos, sem criar arquivo de dados pessoais. A normalização de identidade percorre todas as linhas, preservando conflitos e lacunas. Resposta HTTP diferente de 200, formato incorreto, interrupção de leitura ou limite excedido mantém o recorte pendente. O Retry-After existente continua durável.

A mudança precisa ser conferida com a resposta integral real em homologação antes de uma promoção. O histórico paginado de pedidos é independente desta alteração.

### Respostas simultâneas na fila de observações

A trilha do executor agendado é `transfer_service.run_scheduled` → `history_queue.tick` → `process`. A referência antes da correção para `history_queue.py` é SHA-256 `a37f4954a1d7a271b1bb7c57e21949ea360644c169d130dcb156c74d452f6d39`. Compare o hash completo e os dois chamadores na cópia privada antes de portar. A trilha PostgreSQL do worker de tarefas usa o par `history.py` e `store.py`. As duas trilhas possuem contratos de persistência diferentes.

A fila SQLite só reserva a escrita depois da resposta HTTP. No momento de gravar ou adiar, confere novamente janela, geração, total, página e tentativa. O campo agregado `respostas_superadas` conta respostas de posições já alteradas, inclusive falhas tardias. O fechamento confere a quantidade por página, recibos, contexto, identidade e unicidade dos pedidos. Uma página curta ou um pedido sem confirmação continua pendente. Divergência nas páginas armazenadas preserva a geração em revisão e exige nova leitura. Uma observação completa continua sem autoridade para publicação financeira.

Na cópia isolada, execute `PYTHONPATH=hub:app python -m pytest -q hub/tests/test_history_queue.py`. O teste da agenda executa duas chamadas com respostas artificiais. Confira recibos independentes da fila e da conciliação e o cursor preservado. Repita em cada acesso à mesma fila com os arquivos efetivos. Observe a latência do fechamento em janelas grandes e a contenção com duas conexões. Os novos controles preservam o esquema e o formato dos recibos legados.

Para voltar, interrompa os dois acessos, drene as chamadas e confronte o arquivo ativo com a reserva. Volte ao módulo anterior compatível, mantendo a fila e os recibos atuais. Confirme em isolamento a leitura dos estados posteriores e impeça escritores concorrentes antes de liberar. A versão anterior não protege contra a resposta atrasada. Sem essa contenção, mantenha a escrita da fila suspensa. Não restaure uma fila antiga sobre progresso novo.
