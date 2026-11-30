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
