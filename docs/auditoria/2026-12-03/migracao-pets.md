# Migração Delivery Pets Líder em 3 de dezembro de 2026

## Arquivos e publicações

O SQLite do PC pessoal passou na verificação de integridade e contém 697 pedidos e 1.007 itens. O último estado da Recompra nesse pacote é de 16/11/2026 e contém 391 contatos. O pacote contém o registro de uma tentativa de Analytics bloqueada por ausência do registro da publicação. A revisão publicada nas planilhas é `e336fdab66674f27b773953f80302248`. O ZIP não contém o registro de exclusões dessa revisão.

Em homologação, o PostgreSQL recebeu um corte das três planilhas, validado pela revisão do manifesto antes e depois da leitura. As 39 abas somam 137.435 linhas com os cabeçalhos. A conferência de chaves identificou 773 pedidos nas planilhas, dos quais 658 válidos e 115 cancelados. Há 161 pedidos somente nas planilhas, 85 somente no PC e 612 em ambas as fontes. A publicação definitiva precisa preservar as exclusões aprovadas e conferir os registros divergentes com a fonte oficial. A implantação comercial e o desligamento das planilhas continuam pendentes.

| Origem | Abas | Linhas com cabeçalho |
| --- | ---: | ---: |
| Dashboard | 23 | 36.974 |
| Operação | 13 | 62.675 |
| Histórico | 3 | 37.786 |

SHA-256 do corte conferido no PostgreSQL: `df869d6c7ab396804be9d9c59356f82f992f5cd0a5082fd7ce6b207d20faf67a`.

## Weni e n8n

A campanha da organização Delivery Pets Líder usa o grupo Recompra Pets Líder e aciona o fluxo Recompra Pets Líder D+30 a partir de `pedido_data`, com o horário do campo. O número cadastrado na Weni é (91) 4008-1030. O segmento informou que (91) 98154-3221 também atende o Delivery. A linha (91) 98402-8635 pertence ao Banho & Tosa. A função de (91) 98112-0084 e a associação de (91) 8637-4234 ao Delivery seguem em análise. Para atribuição, conferir o canal da conversa e a evidência de clique junto ao pedido oficial.

O executor do Pets tem uma instância por ambiente. No primeiro ensaio de homologação em 03/12, às 16h43 de Belém, a repetição da mesma execução do Incremental devolveu o mesmo recibo. A consulta ainda não obteve a contagem oficial do dia. A simulação LGPD encontrou 363 pendências. Nos primeiros 40 contatos examinados, os 40 aguardavam decisão. O ensaio não alterou grupos da Weni. A sincronização usa o campo de consentimento do Oscarzinho, uma espera inicial de 15 minutos e nova consulta em caso de campo vazio.

A conferência do inventário do n8n encontrou 50 fluxos não arquivados, incluindo 16 exclusivamente manuais. Os 16 estão identificados como suporte. Os recibos acima são do executor, e não comprovam execução agendada do Pets pelo n8n. A ativação de Recompra, LGPD, Incremental, Noturno, coleta de atendimentos, Analytics e a publicação comercial do Pets precisam de recibos próprios.

## Retomada paralela da FarmaLíder

O publicador passou a dividir as páginas que devolvem HTTP 5xx e retomar a partir das posições pendentes. A revisão v39 foi publicada por retomada automática. A execução seguinte do Incremental no n8n, nº 4033, publicou a v40 com oito pedidos atualizados. No recibo v40 foram lidos 91 de 108 pedidos de 01/12, 112 de 121 de 02/12 e 69 de 74 no corte de 03/12. A API ainda devolvia HTTP 500. O saldo continua em conferência.

## Reconstrução pela API oficial e retomada em produção

O arquivo do PC é o único disponível. A API confirmou a ausência de pedidos PET nas consultas anteriores a 10/08/2026, desde 01/01/1900. Entre 10/08 e 02/12 informou 1.150 pedidos. Homologação e produção gravaram os mesmos 1.145 distintos, incluindo 958 válidos e 187 cancelados. Os 773 pedidos das planilhas estão entre esses registros. A API trouxe mais 372. Cinco posições ainda retornavam HTTP 500 mesmo solicitadas individualmente. A VPS guarda os resultados por página, registra um recibo a cada rodada e mantém uma retomada horária por ambiente até fechar o recorte. A conferência independente do dia 03/12 encontrou 16 pedidos em produção às 17h06. Como o dia permanece aberto, esse número pode aumentar.

| Prova | Recibo |
| --- | --- |
| Histórico em produção | `bbb1f3e2-07e3-4df4-8ef4-bc754a500386` |
| Nova leitura do saldo no serviço de produção | `2d17adf5-0997-4cb8-95ad-9f80db6bf23d` |
| Repetição do histórico em homologação | `cc6abdcf-963e-454e-91ad-6cdd8fb8bb8f` |
| Testes do n8n em homologação | Incremental 4070, Noturno 4071 e LGPD 4072 |
| Testes do n8n em produção | Incremental 4073, Noturno 4074 e LGPD 4075 |

As seis rotinas foram publicadas no n8n 2.46.6. O comando dessa versão apenas atualiza a versão ativa no PostgreSQL. O reinício controlado ocorreu das 17h14min47s às 17h14min58s de Belém, após cópia da configuração. A checagem de prontidão respondeu HTTP 200. As 22 versões ativas coincidiram antes e depois. O monitor encontrou duas conexões dos executores, PostgreSQL e túnel saudáveis. Os dois serviços PET responderam dentro da rede do n8n. O histórico oficial reside em `pet_coleta.pedidos`; a publicação comercial do Métricas e a admissão automática da Recompra D+30 exigem validações próprias.

Às 17h19 de Belém, a agenda de LGPD do Pets concluiu a execução #4084 em produção e #4085 em homologação. Na FarmaLíder, as agendas de produção concluíram LGPD (#4079), coleta de atendimentos com pedido (#4080) e transferências (#4082). O coletor de transferências em homologação continuou sinalizando leitura incompleta da Weni (#4081). O diagnóstico #4083 registrou 264 intervalos para reconferência e zero entregas pendentes ao Hub, com cobertura parcial desde 30/11. Seis execuções manuais antigas da FarmaLíder continuaram marcadas em andamento, sem recibo final. O primeiro disparo agendado do Noturno Pets após o reinício está previsto para 00h12 de 04/12.

Dos 697 pedidos do snapshot histórico disponível do Windows, todos foram localizados na coleta oficial. Oitenta e cinco constavam no snapshot e estavam ausentes das planilhas. A presença de um pedido na API confirma a existência do registro. A elegibilidade comercial continua sujeita às regras do Pets e às exclusões históricas.
