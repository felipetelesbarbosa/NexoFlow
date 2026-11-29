# Transferências nativas no Datalake da Weni

Piloto exclusivo do Delivery FarmaLíder em homologação. Um fluxo separado do n8n consulta o serviço do Hub a cada cinco minutos. O processo consulta a Weni somente por GET. O receptor privado de homologação recebe o UUID original do ticket, o tipo de evento e o horário da abertura. O agendador horário do Insights tem outro workflow.

## Contrato

A consulta ao Datalake usa `/api/v2/events.json` com `date_start`, `date_end`, `key=tool_result` e `value=open-ticket`. O coletor confere a organização do Flows, a ferramenta nativa e o identificador de projeto presente nos parâmetros. O resultado de sucesso traz um literal Python. Somente o campo `uuid` da raiz identifica o ticket. O parser ignora falhas declaradas e outras ferramentas. Um resultado de sucesso sem UUID válido deixa a janela pendente. O registro comprova a abertura pela ferramenta do projeto. O Datalake não identifica individualmente o agente por esse evento.

## Implantação em homologação

1. Construir a imagem do commit testado a partir da raiz de fontes com `docker build -t "$DATALAKE_HML_IMAGE" -f hub/Dockerfile .`. No arquivo privado usado pelo Compose, apontar `DATALAKE_HML_IMAGE` para a imagem aprovada e preencher as variáveis exigidas em `hub/compose.datalake-weni-hml.yaml`. A rede de operação deve conter o n8n e o alias privado `weni-eventos-homologacao`. A rede de saída usa o proxy já autorizado para o Flows. Usar o UUID efetivo de projeto no parâmetro `project_id` do resultado nativo conferido pelo Work.
2. Reutilizar o arquivo privado do token de leitura do Flows e o token do receptor de homologação. Para a chamada do n8n ao coletor, usar uma credencial separada de cabeçalho `Authorization` com valor `Bearer` seguido do segredo do piloto. No contêiner, os três arquivos contêm apenas o valor do respectivo segredo. O serviço não publica portas e precisa de permissão de escrita no volume dedicado.
3. Subir somente o serviço `weni-datalake-hml`. Importar `hub/n8n/transferencias-datalake-farma-hml.json` uma única vez e vincular a credencial do piloto. Rodar manualmente, conferir recibos no banco HML e publicar só este agendador de cinco minutos. O export fica inativo para impedir agendamento antes da instalação e do vínculo da credencial. O workflow desativa o armazenamento de dados de execuções bem-sucedidas, manuais e de erro. A resposta contém somente contagens, códigos de pendência e horários. O n8n pode manter metadados próprios conforme sua política central.
4. Aguardar uma primeira abertura real posterior à ativação. Conferir o horário UTC da Weni, a primeira leitura pelo coletor e o recibo do receptor. Converter os três para Belém no aceite. O campo `segundos_ate_leitura` é o atraso observado e inclui a espera pelo próximo disparo. A API não informa o instante exato em que disponibilizou o evento. Uma reentrega histórica não serve de amostra de latência de uma nova abertura.
5. Repetir a janela, confirmar o mesmo recibo e uma linha para o ticket no receptor HML. Para parar, despublicar só o novo workflow e parar só o coletor. Preservar seu volume e o receptor para conferência e retomada.

## Pedidos que chegaram primeiro

A publicação dos pedidos segue pelo processamento habitual. A visão de consulta em `hub/conciliar-transferencias-farma-hml.sql` lê os pedidos confirmados e os recibos do receptor no instante da consulta. Assim que ambos estiverem disponíveis, a consulta passa a mostrar o vínculo em qualquer ordem de chegada. A emissão igual ou posterior à transferência permite a conciliação. O horário de recebimento no Hub serve para medir atraso. Esta visão não altera receita, CAC, Recompra ou pedidos na READY.

No banco do receptor, expor por leitura a projeção `hub.pedidos_farma_confirmados_para_conciliar` com as quatro colunas abaixo. Conferir a origem na VPS com o responsável pelo repasse e usar a revisão publicada na cópia HML. Se a fonte estiver em outro banco, usar a integração de leitura já autorizada. Cada pedido válido precisa continuar aparecendo, mesmo com vínculo ausente. A projeção deve retirar cancelamentos conforme a revisão e tratar correções pelas chaves oficiais.

| Campo | Contrato da fonte |
| --- | --- |
| revisao | UUID da READY FARMA que publicou o pedido |
| pedido_chave | Texto técnico estável e obrigatório por pedido oficial, sem identificação pessoal |
| emissao | Hora de emissão oficial com fuso |
| ticket_uuid | UUID nativo comprovado para o pedido. Deixar vazio quando essa prova faltar |

A igualdade de horários, o nome do cliente, a chave gerada pelo importador de salas e o identificador de conversa, isoladamente, são insuficientes para estabelecer o vínculo. Havendo versões incompatíveis da emissão ou mais de um ticket candidato, a visão indica “Evidência divergente”. O coletor dispensa credenciais financeiras. Aplicar o SQL com `psql -X -v ON_ERROR_STOP=1` uma vez, sob o papel de implantação HML. Ele valida o nome do banco e os tipos da projeção. A consulta usa as permissões de leitura de quem a executa. A existência desse vínculo na fonte real e os privilégios do leitor são verificações de homologação pendentes.

## Atraso, concorrência e retenção

Cada chamada fixa um corte UTC e relê os últimos 15 minutos. O cursor contínuo recupera intervalos de indisponibilidade em blocos de 15 minutos e só avança quando a janela se completa com dados válidos. Em paralelo ao objetivo da leitura corrente, a mesma execução revisita o último dia em blocos de 15 minutos e o histórico anterior em blocos de três horas, até 30 dias de retrospectiva. As leituras são sequenciais e guardam seus próprios cursores. Essa retrospectiva inicial é uma escolha do piloto, ajustável após medir a latência real. Uma indisponibilidade mais longa é recuperada a partir do cursor salvo. Fora da retrospectiva, uma chegada tardia em intervalo já conferido exige uma revisão histórica direcionada.

Uma página incompleta mantém o ponto de retomada. Um item inválido deixa uma pendência por intervalo e permite a entrega dos tickets válidos. A chave única do receptor deduplica a repetição e a coexistência com o emissor antigo **se ambos apresentarem o mesmo UUID de ticket e o mesmo horário**. Conferir essa condição na migração. Um conflito no recibo exige revisão. O bloqueio no volume exclusivo do coletor impede dois disparos simultâneos na VPS. As demais rotinas utilizam seus próprios volumes e agendadores. Para a implantação, confirmar também limites do proxy e capacidade do serviço Weni sob a frequência real.

O coletor mantém contagens diárias apenas de falhas por motivo. A cada chamada autenticada, remove contagens vencidas há 30 dias e elimina os horários auxiliares de primeira leitura e tentativa de tickets já confirmados há 30 dias. O UUID, horário comercial, recibo, confirmação no Hub, cursores e intervalos pendentes são duráveis. O coletor descarta os retornos brutos após a leitura. O fluxo horário do Insights com OAuth continua independente.

## Aceite na VPS e reversão

Ler primeiro o arquivo privado `/srv/nexoflow/central-hml/ativacao-2911.8CVQEg/privado/HANDOFF_DATALAKE_RETENCAO.md` e conferir seus requisitos adicionais com esta versão. Registrar data de início, corte efetivo e confirmação em horário de Belém. Testar na HML dois disparos simultâneos, retomada após falha no meio da paginação, reentrega após perda de resposta, evento com atraso, pedido anterior à captura, dois pedidos com horários de emissão em lados opostos da transferência e a limpeza de um registro operacional antigo. Na prova de retenção, utilizar uma base descartável. Conferir que o total financeiro do período e o recibo da READY se mantêm.

Medir um ticket natural recém-aberto pela ferramenta da FarmaLíder. Registrar de forma agregada as diferenças até a primeira leitura e até o recibo, a cadência observada do n8n e a contagem antes e depois da reentrega. Um teste com evento histórico não comprova a latência real. Entregar também cobertura da projeção comercial e pendências, sem detalhes de conversas ou pedidos individuais. O evento comprova transferência ao atendimento humano, e a autoria individual da Lili depende de evidência própria.

A promoção e a retirada do emissor antigo dependem do aceite em homologação e da autorização de produção. Manter o receptor de recibos compartilhado. A reversão em HML despublica apenas o agendador novo e para o serviço dedicado, conservando o volume para retomada. A visão de conciliação é somente leitura e pode ser desligada no consumidor independentemente da publicação financeira.
