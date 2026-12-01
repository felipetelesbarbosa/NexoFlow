# Conferência de pedidos da FarmaLíder em produção

O Compose `compose.conferencia-farma-prod.yaml` executa um serviço privado de leitura das fontes. O serviço grava a triagem, o histórico e os recibos em volumes próprios. Ele importa os tickets confirmados do volume do coletor de Chats montado em leitura. Uma repetição conserva as decisões já tomadas para cada ticket.

Use a imagem construída no commit de implantação, as redes privadas do n8n e do proxy de fontes de produção e as credenciais de produção indicadas no Compose. Reserve no proxy um IP exclusivo para o serviço, com saída para Flows na porta 443 e para a API FarmaLíder na porta 3200. A sessão HTTP do cliente limita métodos e caminhos. O serviço exige perfil FARMA, ambiente de produção, escrita real desativada e identificação da execução n8n.

Importe os workflows de conferência incremental e histórica como novos workflows e vincule a credencial de cabeçalho da conferência. Execute primeiro de forma manual. O histórico sugere os últimos dois dias encerrados em Belém e conserva a geração durante o dia. Para retomar uma janela anterior, informe as mesmas datas e UUID da tentativa. Confira a paginação e o recibo na resposta ou em `GET /v1/farma/hibrido/recibos/{execucao_n8n}`. A agenda de 30 minutos do incremental entra em vigor ao publicar seu workflow. O histórico e a coleta de Chats têm disparos manuais.

A publicação financeira, a criação de contatos e as admissões da Recompra seguem pelos respectivos executores comerciais. Para interromper a conferência, despublique sua agenda e pare apenas o novo serviço. Conserve os volumes e recibos para retomada.

Quando uma falha de origem impede a leitura do lote inteiro, o Incremental registra um recibo parcial consultável pelo mesmo ID do n8n. Os tickets do lote continuam aguardando a próxima leitura. O Histórico registra a indisponibilidade e o cursor de retomada quando a API interrompe a extração. Quando disponíveis, os contadores `farmalider_http` e `farmalider_5xx` mostram o número de chamadas e respostas 5xx. Para o aceite da agenda Incremental, confirme na VPS uma rodada concluída e preserve o recibo de qualquer tentativa parcial.

O contador `farmalider_http` inclui a tentativa de ler o cadastro oficial. O recibo registra `CADASTRO_OFICIAL_SEM_RESPOSTA` se a conexão falhar antes da resposta HTTP, e `CADASTRO_OFICIAL_LEITURA_INTERROMPIDA` se falhar durante a leitura do corpo, com o status HTTP recebido.

Depois que o cadastro é carregado, falhas individuais ficam na fila de releitura, ordenada pelo horário da tentativa. O Incremental guarda as decisões confirmadas e usa a rodada seguinte para retomar os tickets pendentes. Uma pausa `Retry-After` da FarmaLíder vale para o Incremental e o Histórico. O limite de leitura compartilhado pelas duas fontes da rodada é de 12 minutos, com margem para registrar o recibo antes do timeout do n8n.
