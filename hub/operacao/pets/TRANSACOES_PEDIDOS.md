# Pedidos PET no Incremental e no Noturno

Esta candidata do [PR 53](https://github.com/felipetelesbarbosa/NexoFlow/pull/53) evolui a referência `d8383cb5`, baseada no [PR 50](https://github.com/felipetelesbarbosa/NexoFlow/pull/50). Em 13/12/2026, o Work mediu o SHA-256 `0afe461e66d172f7bc85e79653848665145590da911a7a7d6577140a32f2321d` para o executor instalado em homologação e produção. O arquivo diverge da referência do PR 53 (`18f3f2e691a54654df9dd4e063b528ce2a56443130bdf77b8ad409917927d574`). A conferência de 13/12 às 19h42 constatou que o executor, o leitor diário e o Histórico montados diferem da candidata. Esta revisão também verifica a identidade dos pedidos por posição em `hub/operacao/pedidos/leitura_diaria.py`. Conferir o hash do leitor montado em `/pet/leitura_diaria.py` junto com o executor. A espera persistente aplica-se ao Incremental e ao Noturno PET desta candidata. O leitor compartilhado controla a ordem das páginas e verifica as posições antes de confirmar a cobertura.

**Preservar o executor instalado.** Recuperar o código completo e os contratos privados do alvo antes de portar e homologar estas alterações. Os nomes de campos abaixo descrevem a candidata. Conferir a compatibilidade com o consumidor dos recibos, os IDs já encaminhados e a política do agendador. A coleta de pedidos tem escopo próprio. A investigação dos 85 atendimentos, da recuperação cadastral e dos escritores do histórico continua separada.

### Porte da geração para o executor instalado

Em 15/12/2026, o hash observado para o executor PET ainda era `0afe461e66d172f7bc85e79653848665145590da911a7a7d6577140a32f2321d`. Use `porte_geracao_legada.py ORIGEM DESTINO` para gerar a candidata em pasta privada. O script exige esse hash e um destino novo. Mantenha o leitor montado em `/pet/leitura_diaria.py` com SHA-256 `f363ec398a81b00b8999c7a23ea5ca5439d891d4525ab9cc444538464710c158`. O porte usa o esquema instalado e a transação do executor para gravar juntos o progresso e o recibo.

Uma janela nova recebe `geracao` em `progresso._nf_fila`. O envio e o consumo registram a mesma geração nos elementos de `fila.encaminhadas` e `fila.recebidas_do_noturno`. O Noturno preserva a prioridade registrada até o primeiro consumo. Uma geração anterior à implantação continua pendente de prova. Se o leitor perder ou trocar a âncora de uma janela com geração, o porte conserva `geracao_invalidada` na fila e o migrador bloqueia a aplicação e o diagnóstico de prontidão. O recibo de consumo conserva a geração do envio que ele recebeu.

No ensaio em PostgreSQL descartável com a imagem instalada, simule duas novas janelas e uma fila antiga. Confira a coincidência da geração nos dois recibos, o commit atômico, a reentrega sem consulta em processo novo, o retorno ao executor anterior sem rearmar o repasse e a invalidação ao mudar a âncora. Mantenha o executor e as agendas de HML compartilhada e produção durante essa conferência. A aplicação em cópia de janelas antigas continua condicionada à prova original ou a uma releitura integral com preservação explícita dos consumos anteriores.

## Contrato de execução

O executor abre uma conexão PostgreSQL direta e exclusiva por requisição. A trava de sessão `pet-pedidos` usa a mesma chave do histórico. O Incremental, o Noturno e o Histórico desta revisão tentam obter a mesma trava antes de consultar a origem. Uma tentativa concorrente termina sem GET. A trava de sessão permanece durante a leitura, com a conexão ociosa entre transações curtas. A rotina libera a trava antes de responder e fecha a conexão mesmo em caso de erro. Ainda é preciso comprovar essa disciplina nos escritores instalados, inclusive no cadastro.

1. Uma transação curta consulta o recibo pela rotina e pelo ID da execução. Se o recibo já existir, a rotina devolve o mesmo resultado sem repetir a leitura. Caso contrário, registra em memória as datas, o progresso das janelas e as versões dos pedidos no recorte.
2. A consulta à API ocorre com a conexão em estado `IDLE`. Os registros normalizados aguardam em memória. A posição zero, se lida, deve corresponder ao primeiro pedido da amostra. A validação alcança o progresso recuperado, as páginas novas e o controle final. Em caso de divergência, a rotina descarta os registros coletados naquela janela e sinaliza resultado parcial.
3. Outra transação confere a sessão, o recibo e o recorte. A versão PostgreSQL `xmin` serve apenas para essa comparação curta. Uma mudança de data, pedido, janela ou prioridade da fila impede a gravação e retorna HTTP 409. Os pedidos são gravados em ordem de ID, seguidos pelas janelas em ordem de data e pelo recibo. Uma falha ao gravar o recibo desfaz todo o lote.

Uma divergência de âncora registra `motivo_releitura=ANCORA_DIVERGENTE` e a `geracao_invalidada` no recibo parcial. A janela continua aberta com nova geração. O executor lê novamente a janela quando ela voltar à seleção. Preserva recibos anteriores e os pedidos já persistidos e exige uma nova leitura da origem antes de confirmar cobertura. Uma contagem de dois pedidos consultados para dois informados é insuficiente se o primeiro for diferente.

### Comprovação das posições na retomada

- Quando há posições lidas em uma janela parcial, o controle e o recibo guardam `prova_posicoes` com rotina, execução e SHA-256. O cálculo inclui segmento, ambiente, dia, ID da janela, geração, âncora, total e a sequência ordenada de posições, IDs, titulares e emissões. O recibo expõe o resumo criptográfico sem essas identidades. A prova só é reaproveitada se o recibo da execução, o controle, o progresso e os pedidos persistidos concordarem. O pedido precisa pertencer ao PET e sua emissão no fuso de Belém precisa cair na data da janela.
- Se a prova faltar ou divergir, o executor confere a posição zero e o titular nas amostras inicial e final. Um titular em conflito continua pendente e o registro anterior é preservado. Para as demais posições herdadas, conserva os IDs esperados em `progresso.revalidar` e recoloca as posições na fila. As pendências anteriores vêm primeiro, inclusive uma página interrompida. Posições contíguas que compõem uma página de oito podem ser agrupadas. O limite continua em 24 consultas e 24 segundos por janela, com retomada do restante no próximo ciclo elegível.
- Ao receber um ID diferente na mesma posição, o executor isola a geração com `POSICAO_DIVERGENTE`. Uma nova leitura completa deve confirmar a cobertura. Por exemplo, se a origem contém os pedidos 12 e 13 e o progresso indica 99 na segunda posição, consultar só a primeira não basta para fechar. A divergência não autoriza excluir o 99 do banco.
- O leitor rejeita linhas de respostas HTTP de erro mesmo quando o corpo se parece com uma página válida. O 404 da primeira página só comprova ausência se o adaptador tiver reconhecido a mensagem oficial de janela vazia.

Um timeout recuperável preserva o progresso disponível e gera recibo parcial. Outra execução com novo ID pode retomar a leitura. Se a resposta da gravação se perder, consultar primeiro o recibo do mesmo ID. A rota LGPD continua com sua transação e sua trava próprias.

## Diagnóstico por janela

O campo `dias[data].falhas` registra a rota fixa `GET pedidos/pet`, etapa (`controle_inicial`, `pagina` ou `controle_final`), limite, página, motivo, classe técnica e HTTP observado. A lista conserva inclusive falhas recuperadas pela subdivisão. O estado final continua dependendo da conferência da janela. O recibo dispensa URL completa, parâmetros de autenticação, corpo e texto bruto da exceção.

| Falha sintética | Motivo | Classe | HTTP |
|---|---|---|---|
| Tempo de leitura excedido antes de obter resposta | FALHA_TRANSPORTE | ReadTimeout | nulo |
| Servidor retornou 500 | ORIGEM_HTTP | HTTPError | 500 |
| Resposta 200 com JSON indecodificável | JSON_INVALIDO | JSONDecodeError | 200 |
| Resposta 200 com envelope inconsistente | PAGINA_INCOMPLETA | ValueError | 200 |
| Limite da API | LIMITE_ORIGEM | HTTPError | 429 |

O HTTP 200 identifica o transporte quando houve resposta. A decodificação ou a validação pode falhar em seguida. Um novo recibo após a retomada registra as falhas daquela tentativa. Preservar os monitores privados e as rotas de leitura humana no porte. Verificar a projeção da Central pela chave de materialização da mesma rotina e execução, inclusive nos parciais.

## Repasse e retomada

- A unidade de repasse é uma janela diária. O Noturno inclui ontem e hoje, o Incremental inclui hoje. Cada rotina pode acrescentar até duas outras janelas abertas. Após a espera da fonte, a janela interrompida por HTTP 429 vem primeiro. No Incremental, as vagas adicionais priorizam os repasses por momento e ordem de encaminhamento. As demais seguem a tentativa mais antiga, com desempate por data.
- O recibo privado relaciona `dias` com os IDs de `encaminhadas_ao_incremental` e `recebidas_do_noturno`. A primeira tentativa elegível do Incremental consome a prioridade, inclusive se o resultado for parcial. A janela volta à rotação normal. A baixa de um dia anterior exige `fechado=true`. Hoje só admite conferência até o corte. O estado da rodada cobre as janelas tentadas. Consultar também `adiadas` por data, ID e motivo.
- O controle guarda origem, geração, primeira observação, tentativas e, em uma reabertura, a ligação com o ID anterior. A revalidação do total e do primeiro ID ocorre antes de reutilizar as posições. Uma mudança da origem reinicia a geração. Um titular ausente ou divergente mantém a posição na fila e o resultado parcial. O titular confirmado e os valores já gravados permanecem intactos até nova resposta compatível. A contagem de divergências no recibo dispensa expor titulares.
- HTTP 429 interrompe a rodada das duas rotinas que usam esta fonte PET. A janela guarda segmento, data, geração, limite, página e prazo mínimo. O executor entende `Retry-After` em segundos ou data HTTP e usa 60 segundos para cabeçalho ausente ou inválido. Um novo ID antes de `retomar_em` recebe um parcial sem GET e sem consumir o repasse. O executor retorna e libera a trava, sem dormir ou criar outra agenda. Ao retomar, a primeira consulta verifica a origem. A página interrompida precede as demais, inclusive após divisão por HTTP 5xx. Uma confirmação final pendente reaproveita as posições já lidas.

## Migração dos repasses em cópia isolada de homologação

Apenas criar a coluna deixa as prioridades antigas sem representação. O provisionamento verifica a prontidão antes de iniciar serviços. O executor também devolve HTTP 503 antes dos GETs de uma nova coleta se faltar a coluna ou uma janela aberta estiver sem controle. O recibo de execução anterior continua disponível pela rotina e pelo ID originais. A rota de saúde verifica apenas o processo.

1. Suspender os acionamentos e os escritores da cópia. Registrar o par imagem e fonte montada, a versão do esquema, os recibos e a fotografia das janelas antes da alteração. O administrador prepara a coluna abaixo na cópia. O provisionador completo configura os dois ambientes e as redes.
2. Confrontar os IDs e as datas com os recibos privados do Noturno e do Incremental. Para cada janela aberta sem controle, identificar o repasse ainda pendente ou declarar explicitamente a ausência de repasse. Comparar a geração, a tentativa acumulada, a primeira observação e a fila ordenada com a evidência da mesma janela. Um recibo de recebimento anterior, sozinho, não comprova a baixa. Não deduzir o ID de repasse da data ou da idade.
3. Usar o arquivo de conexão privado da cópia com banco `nexoflow_datastudio_homologacao` e esquema `pet_coleta` em primeiro lugar no caminho de busca. A suíte usa o banco descartável `nexoflow_hub_hml` e esquemas temporários `pet_test_*`. O utilitário recusa o banco de produção.
4. Conferir o mapa e os totais antes de aplicar. A mesma revisão deve ser aprovada na aplicação. Repetir a conferência e exigir `aplicada=true` com os mesmos totais e SHA-256. Reconciliar as filas e recibos antes de habilitar o serviço.

```sql
ALTER TABLE pet_coleta.janelas ADD COLUMN IF NOT EXISTS controle_pet jsonb;
```

Exemplo com dados fictícios para dois repasses e três posições **antes do primeiro recebimento**. O par de cada entrada em `fila` contém limite e página. Conservar o mapa e o arquivo de conexão fora do Git.

```json
{
  "segmento": "PET",
  "ambiente": "homologacao",
  "repasses": {
    "2026-12-12": {
      "id": "legado-12", "geracao": "geracao-12", "noturno": "origem",
      "primeira_observacao": "2026-12-13T00:10:00-03:00",
      "tentativas": 25, "fila": [[1, 1], [1, 2]]
    },
    "2026-12-07": {
      "id": "legado-7", "geracao": "geracao-7", "noturno": "origem",
      "primeira_observacao": "2026-12-11T14:37:00-03:00",
      "tentativas": 22, "fila": [[1, 1]]
    }
  },
  "sem_repasse": ["2026-12-04", "2026-12-09"]
}
```

A conferência de produção em 13/12 às 19h42 encontrou oito janelas abertas e sete com `progresso._nf_fila`. A cópia de HML de 19h28 tinha controles nas oito janelas. Nenhum desses controles comprovou a geração. A coluna `controle_pet` também estava ausente. **A aplicação na cópia observada permanece bloqueada.** A geração do mapa, uma data, o ID da janela e o horário de atualização não constituem prova da geração. Exigir o valor já registrado na fila, no próprio progresso ou em recibo vinculado ao ID. O teste positivo usa uma prova adicional sintética em `progresso.geracao`. A inspeção da instalação não demonstrou que essa prova esteja disponível.

### Provas por janela

- A aplicação grava somente `controle_pet`. A assinatura inclui o mapa, destino, progresso e atualização originais, controles previstos e recibos do Noturno e do Incremental. A conferência exige segmento PET, homologação, rotina, execução, horário com fuso e `dias`. A ordem temporal considera `corte`, o início da rodada. A candidata grava `leitura` ao confirmar o recibo. No legado sem corte, usar `leitura` ou o instante de repasse comprovado no próprio recibo do envio. Um corte após `janelas.atualizado` bloqueia a migração. A confirmação pode ser posterior à atualização quando o corte da execução estiver comprovado. Confirmação futura, sobreposição de execuções, geração conflitante, identidade ambígua, recebimento órfão, consumo repetido ou baixa incompatível bloqueiam a operação.
- Contar cada execução que consultou a janela como uma tentativa, mesmo se leu várias páginas. Um envio e seu recebimento em duas execuções exigem pelo menos duas tentativas. Se o primeiro recibo comprovar a tentativa 25, o segundo exige ao menos 26. Adiamentos sem consulta não consomem tentativa nem prioridade.
- Na candidata, o ID diário vincula a janela às listas `encaminhadas_ao_incremental` e `recebidas_do_noturno`. Em uma fila embutida, conferir também primeira observação, tentativas e, se presentes, `repasse` e `espera`. A ordem relativa das prioridades da mesma execução precisa coincidir com o envio. O índice na lista filtrada pode diferir da posição absoluta entre os dias. Comparar também a ordem dos IDs recebidos pelo mesmo Incremental a partir do mesmo Noturno. A precedência de página interrompida exige espera comprovada na mesma janela e geração, com prazo já cumprido. A página precisa estar dentro do total do envio e o limite deve ser no máximo 500. O controle inicial de limite e página iguais a um independe da disponibilidade do total. Depois vem o dia obrigatório da rotina e a ordem de envio. Sem controle embutido, uma prioridade exige também evidência de tentativas e primeira observação.
- Para a estrutura observada, o tradutor lê os elementos de `fila.encaminhadas` e `fila.recebidas_do_noturno` por `dia`, `id`, `noturno`, `origem` e `primeira_observacao`. O elemento da lista comprova o ID nesse formato. O controle privado conserva a origem, inclusive o valor nulo explícito. O executor compara a origem e a presença do campo antes do GET e omite esse dado privado do recibo. Só aceita `noturno_consumido` quando coincide com o Noturno cujo recebimento está comprovado no Incremental. Uma nova prioridade exige outro envio posterior comprovado. Validar essa semântica no código montado antes de usar o adaptador. Omitir os IDs já consumidos de `repasses` e listar os respectivos dias ainda abertos em `sem_repasse`. Recebimento parcial não autoriza baixa.
- Exigir `reler_em` com fuso no formato instalado. Por precaução, a candidata aguarda até o maior prazo das janelas antes de consultar a fonte diária. Preservar microssegundos, pois o segundo inteiro ainda pode ser anterior ao prazo. O recibo identifica o adiamento legado como `reler_em` quando não há indicação de 429. Nenhuma página interrompida é deduzida do prazo. Confirmar o alcance do prazo no serviço instalado.
- Validar em cada progresso a âncora, o total e a cobertura pelas posições lidas e pelos pares de limite e página. O primeiro pedido só pode ocupar a posição zero em `lidos`. Quando essa posição constar dos lidos, seu ID deve coincidir com `primeiro`. Divergência, sobreposição, lacuna ou outro formato impedem a migração. Uma janela sem identidade ou repasse anterior só admite o marcador `sem_identidade` se não tiver progresso ou se todas as posições estiverem lidas sem metadados de controle. A primeira rodada elegível inscreve a janela no executor e gera identificadores novos. A inscrição em si não consome tentativa ou prioridade e preserva o horário das datas adiadas.

A conferência deve parar se os recibos ou o código instalado não permitirem comprovar a sequência inteira. Não preencher provas ausentes por edição de recibos. O mapa ilustrado cobre quatro dias e deve ser adaptado ao inventário exato da cópia.

```bash
python hub/operacao/pets/migrar_repasses.py --dsn-arquivo "$DSN_ARQUIVO" --mapa "$MAPA" --conferir
python hub/operacao/pets/migrar_repasses.py --dsn-arquivo "$DSN_ARQUIVO" --mapa "$MAPA" --aplicar "$SHA256"
python hub/operacao/pets/migrar_repasses.py --dsn-arquivo "$DSN_ARQUIVO" --mapa "$MAPA" --conferir
```

A saída distingue a prioridade e o volume ainda pendente.

| Campo | Interpretação |
|---|---|
| `repasses` | Janelas com prioridade não consumida |
| `posicoes_com_prioridade` | Pares de limite e página dessas janelas. Substitui o campo ambíguo `posicoes` |
| `posicoes_a_revalidar` | Posições registradas como lidas no legado, exceto a âncora. O executor exige prova ou releitura antes de aproveitá-las |
| `leituras_pendentes` | Soma de total menos posições lidas para todas as janelas do mapa com total conhecido |
| `leituras_pendentes_repasses` | Parcela dessas leituras nas janelas com envio comprovado, incluindo as já recebidas |
| `janelas_sem_total` | Janelas sem contagem confirmada, excluídas das somas de leituras |

Com duas janelas, três posições individuais e um recebimento parcial que não resolveu nenhuma posição, o plano mostra zero repasses, zero posições com prioridade e três leituras pendentes dos repasses. Conferir também as janelas sem total antes de interpretar qualquer saldo.

A conferência usa uma transação somente leitura. A aplicação usa a trava `pet-pedidos` e bloqueia escritas concorrentes nas duas tabelas sem aguardar a liberação de outra rodada. Revalida banco, esquema, mapa, recibos e progresso. Atualiza somente `controle_pet` na mesma transação em todas as linhas do mapa. A reaplicação intacta mantém as mesmas versões das linhas. Um erro desfaz o lote. Interromper a sequência em qualquer saída diferente de zero.

### Reversão

Antes da primeira coleta, com a cópia parada, a reversão abaixo aceita apenas a mesma revisão e controles ainda idênticos. Ela repõe os nulos originais sem excluir a coluna e volta a bloquear a ativação. Conferir `aplicada=false` e comparar cada fila, horário e recibo com a fotografia anterior.

```bash
python hub/operacao/pets/migrar_repasses.py --dsn-arquivo "$DSN_ARQUIVO" --mapa "$MAPA" --reverter "$SHA256"
```

Na retomada de uma janela parcial o executor atualiza também `progresso._nf_fila` na mesma transação do controle e do recibo. O repasse consumido sai das duas representações. Se a origem renovar a espera, ambas guardam o mesmo prazo e página. Campos auxiliares da fila permanecem privados. A conferência registra se existia fila embutida. Se ela desaparecer, ou se o leitor anterior alterar ID, geração, primeira observação, tentativa, repasse ou prazo em uma única representação, o executor bloqueia a leitura antes do GET. Instantes com fusos diferentes são aceitos quando equivalentes. A janela conferida descarta o checkpoint de páginas.

Após avanço de qualquer janela do mapa, conservar a coluna e o estado mais recente. O comando rejeita o mapa antigo para evitar rearmar um repasse consumido. Interromper acionamentos e reconciliar IDs, prazos, gerações e saldos antes de restaurar um par de código e imagem comprovadamente compatível com o mesmo serviço. Manter a agenda suspensa se a versão anterior ignorar uma espera ou um repasse. Conferir saúde e reapresentar um ID já processado para demonstrar a reutilização do recibo.

## Conferência pelo Work antes de qualquer promoção

- Comparar código, SHA, imagem, arquivos montados, ambiente, destino e esquema de `executor.py`, `leitura_diaria.py`, `historico.py` e do serviço efetivamente responsável pela recuperação de cadastro. Conferir a separação de homologação e produção e identificar todos os escritores de `pedidos` e `janelas`.
- Verificar se a conexão vai diretamente ao PostgreSQL, conforme `provisionar.py`, sem multiplexação de sessões. A checagem do PID ajuda a detectar divergências, mas não substitui essa conferência. Não usar esta versão com pool de transações. Conferir se os demais escritores respeitam a chave `pet-pedidos` e se os limites de inatividade permitem a duração da coleta.
- Em homologação isolada, executar `python hub/tests/run_docker_hml.py --build --pytest` com as dependências do workflow do Hub. O teste `hub/tests/test_pets_executor.py` usa um esquema temporário exclusivo e simula o HTTP. Conferir concorrência, retomada, perda de resposta, erro de conexão e reversão da transação. Reproduzir quatro janelas antigas na ordem 07, 04, 09 e 10/12 com o dia fixado em 13/12. Num Noturno parcial em todas as páginas, conferir 13, 12 e 07/12 no Incremental seguinte e o motivo de adiamento de 04/12. Conferir os conjuntos de IDs, repetir o recibo e verificar que a tentativa seguinte prioriza 04/12 e abre vaga pela antiguidade. Injetar HTTP 429 por 90 segundos, conferir zero GET aos 89 segundos, depois controle, página 1, página 2, controle e dez pedidos únicos. Simular também titular vazio, A, A, B e A no mesmo pedido. Só uma venda deve permanecer.
- Antes da promoção, registrar a versão anterior, o plano de reversão e o saldo por janela. Comparar os IDs da fila de atendimentos com os recibos seguintes e medir entradas, baixas e idade da pendência mais antiga. Investigar separadamente falha de origem, bloqueio SQL e cadastro sem vínculo. Não concluir que a fila comercial foi resolvida com base apenas no recibo da coleta.

## Histórico de períodos fechados

O script de referência conserva os recibos antigos. Para o mesmo intervalo, total e primeiro pedido, uma sobreposição, uma mudança de total ou de âncora, recibos incompatíveis ou conjunto persistido divergente isolam a geração da leitura. O recibo parcial e a indicação de nova geração são gravados juntos. A chamada seguinte lê de novo o intervalo afetado. A primeira identificação de um par legado sobreposto pode ocorrer na retomada, mesmo que a origem já tenha corrigido o resultado.

Uma página subdividida mantém o registro de divisão e as posições já conferidas. Uma falha na âncora final mantém os recibos da leitura. Falha de transporte e resposta ilegível têm motivos distintos e não recebem um código HTTP fictício. O limite 429 preserva a hora de retomada no banco deste leitor histórico. Uma regra compartilhada entre serviços depende do escopo real do limite da origem.

O controle de versões compara os pedidos do intervalo antes da página e na gravação. A trava de sessão é compartilhada com o executor diário. A transação de escrita só começa após a chamada externa. Conflito de titular ou alteração concorrente desfaz a página inteira. O histórico protege a identidade e confere a presença das chaves no recorte antes de declarar cobertura. Essa prova não garante que uma API sem versão tenha fornecido uma fotografia atômica, nem substitui o recibo do publicador.

Em HML, reproduzir 18 registros, página 1 com 16, página 2 repetindo a última posição e omitindo a seguinte. Manter âncora e total. Corrigir a origem e exigir 18 distintos na nova geração. Conferir também divisão em três posições com falha na segunda, retomada só da segunda, titular em conflito, espera após reinício e mudança durante a consulta. O roteiro Docker inclui os casos em `test_pets_historico.py`. Para reverter, conservar as novas linhas em `recibos` e impedir a retomada por leitores antigos que ignorem uma geração invalidada ou uma espera em vigor.

### Critério de retorno do Histórico

A base do PR 50 reutilizou página da geração invalidada e fez chamadas durante um prazo vigente no ensaio independente. Ela está descartada para esse retorno. Com os acionamentos suspensos, testar os fontes montados e a imagem anterior do mesmo ambiente, em cópia, com os recibos da versão atual. Antes de liberar o par, exigir estes resultados.

1. Após invalidar uma geração e recuperar 18 de 18 pedidos, o leitor de retorno deve usar apenas a geração válida. Com ambas as páginas já confirmadas nessa geração, deve fazer apenas os controles inicial e final. Conferir a preservação dos recibos inválidos sem reutilização.
2. Durante uma espera vigente em `historico-espera`, reiniciar o processo e exigir zero GET. Verificar que uma execução concorrente do executor ou do cadastro também impede nova coleta pela trava `pet-pedidos`.
3. Exigir sessão ociosa durante HTTP, liberação da trava no encerramento e ausência de escrita sobre pedido alterado durante a consulta. Os testes em `hub/tests/test_pets_historico.py` verificam essas propriedades para a candidata. O serviço contínuo montado, o cadastro e o par anterior precisam repetir o ensaio isoladamente.

O script antigo pode ser chamado diretamente sem conhecer as novas regras. O repositório não contém o acionador contínuo instalado. Manter esse acionador suspenso até haver evidência do teste do par de retorno.

### Conferência financeira na retomada

A prova `pedido-integral-v2` inclui o hash canônico de cada registro normalizado, com o estado, frete, itens e receita. Uma prova antiga ou divergente exige reconferência das posições dentro do orçamento da janela. A espera após 429 continua valendo. Ao fechar uma leitura não vazia, o executor relê os pedidos gravados em ordem, com trava compartilhada até o commit, e compara a prova calculada em memória. Se um gatilho alterar o valor ou a elegibilidade, a transação da confirmação é revertida com código 409. Não há consulta HTTP durante essa trava.

Em cópia privada, medir memória, duração e espera por travas em janela grande. O executor lê o JSON normalizado das datas escolhidas e executa mais uma consulta por data confirmada com pedidos. A assinatura não detecta por si só uma alteração silenciosa na API. Manter a reconferência histórica. Confirmar a geração por fonte independente antes de migrar e preservar os controles, filas e recibos ao retornar.

### Diagnóstico de leitura antes do mapa

Na cópia isolada do esquema PET, use o mesmo papel do executor da cópia. Este comando só consulta o PostgreSQL de homologação e funciona antes de adicionar a coluna de controle.

```sh
python3 -B hub/operacao/pets/migrar_repasses.py --dsn-arquivo "$DSN_ARQUIVO" --diagnosticar
```

A saída informa o estado de `controle_pet`, permissões de tabela ausentes, número de janelas abertas e quantas têm geração sustentada pelo progresso, fila ou recibos da mesma identidade. Uma janela sem identidade e com trabalho pendente entra também na contagem de geração pendente. A prévia considera o formato com fila embutida. Uma geração declarada só no futuro mapa não supre uma lacuna. O resultado 0 permite avançar à conferência do mapa. O resultado 2 indica pré-condição pendente. O resultado 1 indica falha de leitura ou contrato. Em qualquer pendência, conserve A e a fila. Registre apenas agregados.

Confirme os privilégios na cópia sem ampliar acessos. A checagem das permissões de tabela é conservadora. As permissões de bloqueio do operador da migração e os privilégios efetivos nos leitores de Anúncios precisam de prova própria. A prévia não autoriza aplicar, não gera SHA de aplicação e não substitui o ensaio com concorrência, reversão e recebimentos. O aplicador segue restrito à homologação e recusa estado temporário, filtrado por política de linhas ou coluna de controle com valor padrão. Se a versão anterior não puder consumir o progresso gravado por B, suspenda o escritor afetado. Preserve as admissões e o consumo de prioridade. Nunca recrie a geração pela data ou pela contagem de tentativas.

### Compatibilidade na cópia de HML de 14/12

Execute primeiro `migrar_repasses.py --dsn-arquivo CAMINHO_PRIVADO --diagnosticar` no banco isolado. O código 2 indica inspeção concluída com impedimentos. Confira formatos na raiz e na fila, contagens sem lista por rotina, janelas afetadas, sem identidade e sem geração. A soma das janelas afetadas com as demais pode repetir uma janela. Recibo sem lista nunca comprova ausência de repasse. Escopo diário desconhecido bloqueia todo o mapa. Lista presente e inválida continua sendo erro. A assinatura inclui todos os comprovantes.

Para um lote legado já consumido em ordem inversa, a opção booleana `conferir_ordem_legada` no mapa privado exige os dois lotes integralmente equivalentes, identificação da origem e consumo persistido em cada controle instalado. A prévia informa `lotes_invertidos`. O controle preserva os índices de envio e consumo desde zero. Nenhuma prioridade consumida é reaberta. Preserve a geração original e obtenha prova explícita de cada ID antes de migrar. Quando faltar prova, permaneça no executor legado até o encerramento comprovado. Jamais invente identidade pela data ou execute dois consumidores. Refaça prévia, ensaio de aplicação, reversão por assinatura e comparação com a cópia inicial antes da troca.

O Incremental pode aguardar uma única vez até um segundo por rodada. Ele libera a trava fora da transação, retoma a exclusão mútua e verifica tudo novamente. Prazo maior, trava ocupada ou prazo ainda vigente impedem a consulta prematura. O Noturno mantém a regra anterior. A reversão após novas escritas exige reconciliação das duas representações da fila e dos recibos, sem restaurar dados antigos sobre progresso novo.

### Dois consumidores concorrentes no ensaio isolado

Em PostgreSQL descartável, execute `pytest hub/tests/test_pets_migracao.py -k reabertura` com o ambiente de testes do Hub. O ensaio confronta duas execuções de IDs distintos durante a pausa de meio segundo, abre novas sessões e repete ambas após uma terceira rodada. No lote novo, apenas a primeira execução a obter a trava recebe as duas prioridades. No lote antigo com inversão comprovada, nenhuma execução as recebe de novo. A falha simulada da origem mantém a necessidade de releitura.

Na cópia, compare a prévia com o estado inicial, aplique e reverta pela mesma assinatura antes de consumir. Confira igualdade dos dados. Reaplique e teste os dois cenários com fontes simuladas. Depois de progresso novo, exija a recusa de reversão pela assinatura antiga e a preservação dos recibos. Esta prova não autoriza alternar leitores incompatíveis. Uma nova sessão de banco não substitui o ensaio de reinício da imagem.

### Reentrega após reinício do processo

A regressão de reabertura também inicia outro interpretador com `spawn` para cada cenário. Ele abre uma conexão no esquema descartável do teste, sem acesso à sessão HTTP nem aos arquivos do serviço. A reentrega dos dois IDs originais, depois de uma rodada posterior, deve devolver os mesmos recibos em ordem inversa de solicitação. O teste confronta pedidos, progresso, recibos, controles e versões das linhas antes e depois. Inclui o lote novo e o legado já consumido em ordem inversa.

Na cópia privada, confira separadamente o reinício da imagem com o mesmo volume e banco. O ensaio em processo novo não valida a imagem instalada. Antes de qualquer consumo, compare o estado completo na ida e na volta. Depois de progresso, exija que o retorno pela assinatura antiga seja recusado e que o leitor anterior reconheça o progresso mais recente.

### Prioridade no porte do executor instalado em 15/12/2026

O Incremental mantém hoje e até duas janelas adicionais. Primeiro entram os repasses não consumidos. Dentro de cada grupo, vale a ordem de atualização e dia da consulta. O Noturno conserva o envio anterior até o consumo, inclusive nos registros legados. Ao esgotar o orçamento com leitura parcial sem erro, o progresso fica elegível no ciclo seguinte. As falhas explícitas da fonte conservam a espera progressiva.

Regressão em PostgreSQL descartável com origem simulada: criar ontem sem repasse e dois dias anteriores com repasses distintos, executar o Incremental, exigir os dois recebimentos e repetir com outra execução. A versão anterior adiou um repasse. O porte corrigido recebeu os dois e a repetição recebeu zero. Conferir também falha no commit, retomada, invalidação da âncora e retorno ao executor anterior. A implantação deste porte preserva a fila legada e não autoriza preencher gerações antigas.

### Diagnóstico dos repasses e redução de tentativas

Em transação somente leitura, executar conferir_repasses.sql com psycopg e os parâmetros (ambiente, ID do Noturno, ID do sucessor), todos como texto. A consulta lê o contrato instalado com fila e retorna somente contagens. Exigir origem válida, sucessor presente, listas presentes, IDs distintos e uma única recepção por janela. Conferir a geração separadamente antes de qualquer migração. Repasses sem geração podem demonstrar correspondência operacional, mas continuam sem prova para a migração.

No Histórico e no leitor diário, 502, 503 e 504 conservam a página para a próxima tentativa. O Histórico também interrompe a leitura em falha de transporte. A divisão em posições individuais continua disponível para HTTP 500. A cobertura continua parcial até a validação completa. Verificar as versões montadas antes do porte.

### Retomada instalada em 15/12/2026

Usar `porte_retomada.portar(modulo, bytes_originais)` sobre a cópia privada de cada ambiente. O porte verifica as duas revisões e aceita a reaplicação do mesmo resultado. A montagem de `leitura_diaria.py` é exclusiva e somente leitura por serviço. O Histórico e a auditoria D+30 escolhem os respectivos arquivos por ambiente. Manter o roteador de D+30 com a lista fechada hml/prod.

O próximo Incremental confere hoje e até duas janelas antigas elegíveis, priorizando repasses. Preservar o prazo de releitura e os recibos. Analytics segue o coletor horário, com até três recortes incompletos por rodada e validação da âncora. Falha de transporte conserva a página. A auditoria natural de Recompra consulta novamente os estados não terminais. Falhas terminais mantêm o recibo parcial, sem reenvio. A ausência de uma posição ou de confirmação de entrega não autoriza preencher valores.

Para voltar, restaurar a composição anterior do serviço afetado e recriar somente esse serviço com a imagem preservada. Restaurar o leitor de Histórico daquele ambiente e apontar somente a entrada correspondente de D+30 ao auditor anterior. Conferir saúde, segmento, banco e saldo antes de liberar nova rodada. Nunca restaurar dados comerciais sobre recibos mais novos.

### Conferência de datas da posição pendente

O leitor diário PET tenta outra representação apenas para uma posição individual já pendente com primeira posição comprovada, sob o mesmo orçamento. Após um 500 ou um 404 sem conteúdo confirmado, pode efetuar um GET adicional por dia com a data inicial e a data seguinte, sem horários. Conferir o segmento, o dia de emissão, o total, a posição, a identidade e a âncora antes de fechar o dia. Não aceitar linha da meia-noite seguinte, duplicata ou total divergente. A leitura original de controle permanece obrigatória.

Um pedido válido em 200 tem precedência. Um 404 representa ausência no intervalo exato consultado, sem apagar pedidos ou posições conhecidos. Um 500 conserva a pendência por erro da origem. Não usar o mesmo dia sem horas nas duas pontas para comprovar ausência no dia civil. Para o leitor legado, usar `porte_retomada.portar_datas` sobre a cópia de cada ambiente e conferir os hashes antes de tocar na montagem.

### Retomada no limite da rodada com fila legada

O executor com fila em `progresso._nf_fila` pode deixar uma janela de fora quando o prazo termina frações de segundo depois do corte do Incremental. Para a versão com geração, usar `porte_prazo_legado.portar` em cópia privada dos bytes do executor. A função exige o SHA-256 de origem e devolve o código do mesmo serviço. Conferir o hash do resultado em HML e produção. O adaptador pressupõe acesso direto ao PostgreSQL e até duas vagas para datas anteriores.

Antes da trava, uma consulta somente leitura verifica o recibo e os prazos. Um repasse ainda sem consumo tem precedência imediata. Se houver vaga, o executor fecha a conexão e espera uma vez, por até um segundo. Depois adquire a trava original, confere novamente o recibo e seleciona as datas com o relógio atual. O campo aditivo `fila.espera_planejada_us` guarda a espera prevista. Um prazo posterior continua valendo. Sem alteração de agendas, geração, forma de consumo, projeção ou esquema.

No ensaio descartável, uma janela com 850 ms restantes era omitida pela versão de referência. Verificar inclusão na mesma rodada, nenhuma antecipação, fechamento concorrente da janela, reinício, reentrega do recibo e prioridade do Noturno. Para retornar, restaurar o arquivo anterior somente no serviço afetado, conferir o hash montado e a saúde após reinício. Manter os recibos, inclusive os que contenham o campo adicional.
