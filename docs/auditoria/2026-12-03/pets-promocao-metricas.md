# Pets Líder no Métricas de produção

A primeira etapa disponibiliza receitas, pedidos, clientes e atendimento humano em leitura. A evidência de 03/12 registra o frontend `pets-hml-0312-5`, a API `pets-hml-0312-3` e os recibos `noturno:4134` e `incremental:4136` em homologação. Os dois recibos sustentam 1.161 pedidos distintos, dos quais 973 válidos e 188 cancelados. O primeiro Noturno foi manual. O recibo do próximo fechamento agendado precisa de conferência própria. [Homologação](metricas-pets-homologacao.md) · [Reconstrução dos pedidos](migracao-pets.md)

## Primeira entrega

1. Vincule as imagens da Web e da API aos SHAs de origem e digests aprovados. Confirme a versão com a interface do Pets habilitada e o catálogo das onze abas. Aplique o acesso de produção somente ao segmento PET e teste com usuário autorizado e usuário de outro segmento.
2. Use a projeção do PostgreSQL PET de produção para leitura. Antes de abrir as abas, confira o recibo e compare dois filtros e uma virada de mês em **produção**, usando o mesmo corte no painel e no banco. Os valores de homologação são referências de regressão.

| Intervalo em 2026 | Pedidos válidos | Compradores | Receita com frete |
| --- | ---: | ---: | ---: |
| Novembro | 368 | 325 | R$ 62.430,21 |
| 01 a 03/12 | 51 | 50 | R$ 7.592,69 |
| 30/11 a 01/12 | 35 | — | R$ 4.925,18 |

3. Abra **Resumo, Vendas, Meus clientes, Pedidos dos clientes, Produtos mais vendidos, Curva ABC e Base de clientes** após a conferência. Enquanto houver lacunas no histórico ou no registro de exclusões, exiba **Dados parciais** e a última leitura válida. Informe a cobertura no LTV, na recorrência e nas tabelas que usam o histórico. Teste paginação, PDF e grade de 390 px. Preserve o leitor e a configuração anteriores para reversão da interface.
4. **Atendimentos e Avaliações** podem mostrar a carga humana com período e horário de referência. Confira as contagens de uma a cinco estrelas e a média ponderada. Ative a atualização recorrente da carga somente depois de uma rodada manual e da primeira execução natural em homologação, verificando a deduplicação por dia, a Weni do Pets e a continuidade após falha. Para Oscarzinho, indique cobertura pendente até haver evidência da origem.

## Pendências de fontes

| Parte | Evidência necessária para liberar |
| --- | --- |
| **Anúncios e Pedidos dos Anúncios** | Importar Meta Ads da conta autorizada e classificar por data, anúncio, criativo e canal efetivo do Pets. Conferir ao menos um vínculo verificável entre clique, conversa na Weni e pedido oficial em até 168 horas. Deduplicar pedidos e separar mídia observada de resultado comercial confirmado. Manter as abas em análise quando a fonte faltar. |
| **Histórico** | Consultar o saldo atual e retomar as cinco posições individuais com HTTP 500, sem transformar erro em dia vazio. Repetir o recorte fechado, comparar os IDs distintos, cancelamentos e centavos com o recibo da origem. Caso uma posição continue indisponível, guardar causa, período e cursor. |
| **Exclusões históricas** | Procurar o registro no Windows, no manifesto anterior e em backups autorizados. Confrontar o pedido com o motivo da exclusão. Se a evidência faltar, manter a lacuna indicada no painel e na reconciliação. |
| **Recompra D+30** | Confirmar identidade, consentimento e último pedido oficial. Conciliar histórico e exclusões e comprovar o executor único antes de habilitar admissões. Validar em homologação pelo recibo do executor e pela operação da Weni. |

A promoção da leitura do Métricas tem aceite próprio. A comprovação de escrita e agenda da Recompra segue por fluxo e ambiente. Para fechar a primeira etapa, registre os versões Web/API, SHA e digest, período e horário em Belém, revisão ou recibo, valores em centavos e o que ficou parcial.

## Conferência das salas marcadas como pedido

No projeto Delivery Pets Líder, a etiqueta **Pedido** seleciona atendimentos para conferência com a fonte oficial. **Pedido** junto de **Cancelamento** ou **Pedido não concluído** exige revisão. Um pedido válido pode aparecer em uma sala com outra etiqueta. O fechamento percorre os pedidos da API do segmento independentemente das etiquetas.

Para conferir uma exportação original em leitura local no Linux, execute na raiz do checkout com os dois caminhos privados e o instante de corte com fuso. O comando usa o mesmo leitor de planilhas da rotina Delivery e exibe somente contagens.

```sh
NEXOFLOW_PERFIL=PET python app/delivery_spreadsheets.py --contatos "$ARQUIVO_CONTATOS" --salas "$ARQUIVO_SALAS" --corte "$CORTE"
```

O leitor relaciona os identificadores de contato entre Chats e Flows a partir dos endereços nativos do canal e separa vínculos ausentes ou ambíguos. Os campos de cadastro copiados para a sala podem conter um pedido anterior. A conciliação atribui à etiqueta o papel de selecionar candidatos. A receita, o CAC e o ROAS dependem da comprovação individual da compra e do vínculo com o anúncio.
