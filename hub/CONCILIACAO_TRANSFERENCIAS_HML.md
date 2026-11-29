# Conciliar transferências e pedidos do Delivery FarmaLíder

A execução no Hub lê o volume já usado pelo coletor Datalake, os tickets nativos e os contatos da Weni e o diretório e histórico paginado oficiais da FarmaLíder. A publicação financeira continua independente. Rode manualmente em homologação antes de conectar o processo a uma agenda comercial.

## Regras

- Use o UUID raiz recebido do coletor para localizar o ticket em `GET /api/v2/tickets.json`. O cabeçalho do pedido vem da FarmaLíder, com a data e a hora oficiais. O filtro Weni usa a data de modificação e permite encontrar tickets modificados após o período comercial. Compare o contrato real de `uuid` e `contact` com a amostra privada do Work no primeiro teste.
- Confirme a identidade pelo CPF válido e único ou, na falta dele em uma das fontes, por nome completo e telefone. Aceite variantes de país e nono dígito compatíveis. A falta de DDD exige candidato único nas duas fontes. DDDs explícitos conflitantes, número compartilhado e CPFs válidos divergentes seguem em revisão. A regra nova é exclusiva de transferências. O índice usado nos Anúncios mantém a política já publicada.
- A janela inclui o instante da transferência e o limite de 24 horas depois. Um atendimento pode estar ligado a vários pedidos. Um pedido com mais de um atendimento candidato fica pendente. A identificação de uma compra do cliente dentro da janela indica associação temporal ao atendimento.
- Lacunas no Datalake deixam os resultados do recorte como provisórios. Um pedido pode aparecer como “Um candidato com cobertura parcial”. Use os tickets históricos para o aceite das regras e a amostra de transferência nova para medir latência. A leitura inclui as 24 horas anteriores ao início do recorte e reler o mesmo intervalo permite incorporar tickets atrasados.
- Contato ausente exige leitura completa dos contatos e cadastro único na fonte oficial. A opção de criação revalida o pedido por número antes de criar. Usa fonte FARMA em leitura, token de escrita separado, organização Weni **Laboratório e Homologação**, nome e telefone com DDD, mais o CPF quando válido. A rotina usa o mesmo cliente de criação e a mesma busca preventiva de variantes do Windows. Registra a tentativa antes do POST e, se a resposta for incerta, só resolve a tentativa após encontrar o contato em nova leitura. Os grupos e o consentimento de marketing não são alterados.

## Execução para o Work

1. Leia o handoff privado `/srv/nexoflow/central-hml/datalake-7650bc7b/private/HANDOFF_CONCILIACAO_IDENTIDADE_29NOV.md`. Confira que o volume é o mesmo do coletor FARMA de homologação. Construa a imagem do commit candidato em worktree separado. Mantenha a imagem em uso pelo coletor e use a nova tag somente no comando do serviço avulso.
2. Use os arquivos de credenciais de leitura Weni e FarmaLíder já aprovados no proxy de fontes, montados somente para o serviço. Defina `CONCILIACAO_HML_REDE_PROXY` para a rede privada do alias `farma-fontes-egress`; `CONCILIACAO_HML_FARMALIDER_FILE` para o arquivo de leitura; e, somente no ensaio de criação, `CONCILIACAO_HML_WENI_LAB_FILE` para o arquivo do token exclusivo da organização de laboratório. Os arquivos ficam na VPS.
3. Mantenha o mesmo nome de projeto Compose usado pelo coletor. Com as variáveis atuais do coletor e a tag nova apenas nesta execução, rode um recorte das amostras dirigidas:

   ```sh
   docker compose -p PROJETO_ATUAL -f hub/compose.datalake-weni-hml.yaml \
     -f hub/compose.conciliacao-transferencias-hml.yaml \
     run --rm weni-conciliacao-hml --inicio AAAA-MM-DD --fim AAAA-MM-DD
   ```

4. A saída é agregada. Confira CPF, nome e telefone, limite de 24 horas, mais de um pedido e sobreposição de atendimentos. Onde a cobertura estiver parcial, entregue a causa e os candidatos sem marcá-los como confirmados. Se o serviço não localizar o UUID nas páginas de tickets, verifique a resposta oficial já consultada e o filtro de modificação com uma amostra sanitizada. Use o intervalo efetivo e anote o horário de Belém.
5. Para validar a criação, repita o comando com `--criar-no-laboratorio`. No arquivo privado usado pelo Compose, informe o código oficial de um único cadastro controlado e autorizado em `CONCILIACAO_HML_CLIENTE_TESTE`. Confira o destino antes do POST e execute novamente. Valide uma criação e, na segunda rodada, zero criações. Simule uma resposta perdida em ambiente de teste e confirme a reconciliação pela leitura. Se o destino não tiver a organização e a credencial esperadas, o POST fica bloqueado.

O arquivo privado `conciliacao.sqlite3` armazena somente chaves técnicas, situações e corte. Cada recorte tem uma linha por pedido, substituída atomicamente quando reconsultado. A criação tem controle por cliente. A READY, a atribuição de anúncios, o coletor de cinco minutos e o webhook anterior continuam independentes. Este serviço avulso implementa o ensaio de homologação. A automação comercial usa as evidências desse aceite.
