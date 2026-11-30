# FarmaLíder · Conferência de fontes · Homologação

O Compose sobe um serviço avulso em uma rede privada. Os workflows de Analytics e Meta Ads começam inativos e só têm disparo manual. Use as credenciais e o proxy de leitura aprovados para o ensaio FARMA. O n8n autentica cada operação com um token privado distinto. A execução não tem credenciais de publicação.

## Analytics
O serviço usa o contrato paginado e a normalização financeira que o Windows já utiliza. Cada recorte tem uma base privada própria e retoma a partir da última página confirmada. Se o total ou a composição das páginas mudar durante a consulta, a próxima rodada reinicia a janela para obter uma leitura coerente. Repetir um recorte terminado reapresenta a leitura guardada. Para uma regressão nova, use um volume descartável com o mesmo intervalo. O resumo contém contagens, total em centavos e horários. Compare com uma projeção de homologação da mesma origem e período. A READY v20 congelada serve de referência para os valores aprovados, com diferenças de corte descritas.

## Meta Ads
A consulta verifica conta, moeda, datas diárias e unicidade da combinação anúncio/dia. Os valores retornados são observações da conta e podem incluir mais de um segmento. Somente a classificação oficial por anúncio, o vínculo autorizado com as vendas e a prova de primeira compra permitem publicar os indicadores FARMA. Dados faltantes permanecem indisponíveis. O CAC continua como **Histórico de compras incompleto**. A fase de publicação deve reutilizar a classificação, política de atribuição de sete dias e recuperação de linhas omitidas do processo Windows. A cadência de produção autorizada de Anúncios é horária.

## Instalação e reversão
1. Construa a imagem em checkout separado a partir do SHA do PR. Preencha as referências privadas exigidas em `compose.fontes-farma-hml.yaml`. A rede interna deve permitir somente a rota privada pelo proxy de cada fonte. O endpoint requer as credenciais HML de cada fluxo.
2. Suba somente `farma-fontes-hml`. Importe `conferir-analytics-farma-hml.json` e `conferir-meta-farma-hml.json`, vincule os tokens e faça um disparo manual de cada fluxo. Analytics permite editar o recorte da execução manual. Meta usa os sete dias anteriores e o dia atual.
3. Confira o resumo sanitizado, a preservação da última leitura completa após falha e o ponto de retomada. Registre hora de Belém e cobertura. A implantação desse serviço HML não substitui o publicador oficial.
4. Para reverter, suspenda os disparos e pare somente o serviço novo. Mantenha o volume privado, os checkpoints e as evidências de teste.

## Conferir a publicação financeira no Linux

O piloto manual usa o SQLite do Analytics do PR #29 e projeta pedidos, itens, cobertura, resumo financeiro e LTV pelas mesmas rotinas do Windows. Confronta quantidades de pedidos recebidos, válidos e cancelados, além de produtos, frete e faturamento no PostgreSQL contra o recorte lido em centavos. Seu aceite cobre somente o histórico paginado daquele recorte. Anúncios, consolidação incremental de várias janelas e publicação comercial têm aceite próprio.

1. Conclua a leitura da janela no serviço HML e confira as pendências. Para a amostra de 27/11, a referência congelada registra 56 pedidos válidos, R$ 12.846,85 em produtos, R$ 189,81 em frete e R$ 13.036,66 de faturamento. Documente diferenças de corte.
2. Provisione uma **nova instância PostgreSQL privada e vazia**, sem ligação com o banco oficial ou a cópia congelada v20. Use o nome de banco do contrato, `nexoflow_datastudio_homologacao`. Nessa instância, execute o instalador oficial `python -m integrations.datastudio.admin --dsn-file /run/secrets/admin_do_piloto --ambiente homologacao --segmento FARMA`. Como proprietário da instância de ensaio, marque o banco com `COMMENT ON DATABASE nexoflow_datastudio_homologacao IS 'nexoflow:piloto-financeiro:farma:hml'`. Provisione login e segredo privados para o papel criado `nf_ds_farma_publish`. Só esse papel é montado no processo de publicação. A abertura da primeira revisão exige versão ativa zero sob trava no servidor.
3. Compile a imagem com o Dockerfile do Hub e o argumento de build `NEXOFLOW_SOURCE_SHA` igual ao SHA completo do checkout limpo. Confira o rótulo `org.opencontainers.image.revision` e fixe o digest da imagem que será executada. O recibo oficial inclui esse SHA. Configure as quatro referências em `hub/compose.financeiro-piloto-hml.yaml` para a imagem candidata, a rede interna exclusiva do piloto, o volume de fontes existente e o arquivo privado de conexão do papel de publicação. O SQLite entra somente para leitura. Execute no checkout da candidata:

   ```sh
   docker compose -f hub/compose.financeiro-piloto-hml.yaml run --rm financeiro-piloto --inicio 2026-11-27 --fim 2026-11-27
   ```

4. Registre o UUID, a versão, o hash do manifesto, os lotes e os totais do recibo de **ensaio**. A repetição do comando com a mesma fonte recupera a mesma revisão. Se o processo cair, repita o mesmo comando após verificar a disponibilidade do banco. Ele confere os recibos e o selo já gravados. Pendências financeiras, fontes incompletas e snapshots alterados exigem revisão antes do aceite. A comparação final usa a revisão recém-confirmada no banco de ensaio. Se apresentar divergência, preserve a revisão para a investigação e mantenha o aceite pendente. Para outro recorte, use outra instância vazia.
5. O serviço é avulso e termina após a conferência. Para suspender o ensaio, interrompa os disparos manuais e preserve o banco do piloto e seus recibos. O coletor, o volume original do Analytics e a READY congelada têm ciclos independentes.

### Ampliar o ensaio com janelas completas

O modo `--janela INICIO FIM` recebe datas civis de Belém. Cada par identifica um snapshot completo do PR #29. A execução informa os recortes cobertos e as datas sem cobertura entre eles. Um dia descoberto permanece sem medição. A interseção de duas janelas deve conter os mesmos IDs e registros de pedidos. O piloto conta cada pedido oficial uma vez e recalcula os produtos, o frete, o faturamento e o LTV da união. Uma divergência de identidade, valor, estado ou população interrompe o ensaio antes da abertura de outra revisão.

1. Mantenha a instância do piloto de 27/11 e a cópia v20 separadas. Prepare **uma terceira instância privada vazia**, com o instalador e o papel dedicados descritos acima. Marque somente esse novo banco com `COMMENT ON DATABASE nexoflow_datastudio_homologacao IS 'nexoflow:piloto-financeiro:janelas:farma:hml'`. Use um projeto Compose de ensaio próprio, sua rede interna e sua referência de credencial. O modo de uma janela do PR #31 mantém a marca anterior.
2. No serviço de leitura, conclua e conserve os snapshots dos intervalos que serão testados. Exemplo com sobreposição em 27/11, para quando ambas as janelas estiverem disponíveis:

   ```sh
   docker compose -f hub/compose.financeiro-piloto-hml.yaml run --rm financeiro-piloto --janela 2026-11-26 2026-11-27
   docker compose -f hub/compose.financeiro-piloto-hml.yaml run --rm financeiro-piloto --janela 2026-11-26 2026-11-27 --janela 2026-11-27 2026-11-28
   ```

3. Confira o UUID e o manifesto da primeira revisão antes da extensão. A próxima revisão confere o recibo da base e exige todas as janelas anteriores íntegras e ao menos uma adicional. Repetir a mesma seleção, inclusive em outra ordem, recupera o mesmo recibo. Após uma interrupção, reapresente a mesma seleção e confira a retomada do lote ou do selo.
4. Compare os pedidos e valores na união com a fonte para o mesmo corte, incluindo um comprador e um pedido presentes em duas janelas. Registre os totais, cobertura por janela e recibos agregados. A consolidação usa SQLite temporário de uso exclusivo do processo. Se o espaço temporário for insuficiente, dimensione o ensaio e retome com os mesmos snapshots.
5. A atualização de uma janela histórica já confirmada exige investigação e nova referência. O modo atual cobre a extensão de uma base de ensaio com snapshots imutáveis. A revisão financeira de produção, a agenda Windows e a atribuição de Anúncios têm aceites próprios. Para suspender o ensaio, interrompa os disparos manuais e preserve o volume e os recibos do novo banco.
