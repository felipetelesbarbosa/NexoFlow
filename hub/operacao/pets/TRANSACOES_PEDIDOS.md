# Pedidos PET no Incremental e no Noturno

Esta candidata parte do commit `a800e0d` do [PR 50](https://github.com/felipetelesbarbosa/NexoFlow/pull/50). O teste local reproduziu uma transação PostgreSQL aberta durante os GETs de pedidos nas duas rotinas. A auditoria não comprovou qual versão da coleta ou da recuperação cadastral roda na VPS. O resultado deste teste não explica por si só os 85 atendimentos pendentes, os erros de conexão ou o deadlock relatados.

## Contrato de execução

O executor abre uma conexão PostgreSQL direta e exclusiva por requisição. A trava de sessão `pet-pedidos` usa a mesma chave do histórico. O Incremental e o Noturno continuam mutuamente exclusivos. O gravador de páginas históricas pode esperar pela trava durante a leitura. O executor libera a trava antes de responder e fecha a conexão mesmo em caso de erro.

1. Uma transação curta consulta o recibo pela rotina e pelo ID da execução. Se o recibo já existir, a rotina devolve o mesmo resultado sem repetir a leitura. Caso contrário, registra em memória as datas, o progresso das janelas e as versões dos pedidos no recorte.
2. A consulta à API ocorre com a conexão em estado `IDLE`. Os registros normalizados aguardam em memória. Se o total ou o primeiro pedido mudar na conferência final, a rotina descarta os registros coletados naquela janela e sinaliza resultado parcial.
3. Outra transação confere a sessão, o recibo e o recorte. A versão PostgreSQL `xmin` serve apenas para essa comparação curta. Uma mudança de data, pedido ou janela impede a gravação e retorna HTTP 409. Os pedidos são gravados em ordem de ID, seguidos pelas janelas em ordem de data e pelo recibo. Uma falha ao gravar o recibo desfaz todo o lote.

Um timeout recuperável preserva o progresso disponível e gera recibo parcial. Outra execução com novo ID pode retomar a leitura. Se a resposta da gravação se perder, consultar primeiro o recibo do mesmo ID. A rota LGPD continua com sua transação e sua trava próprias.

## Conferência pelo Work antes de qualquer promoção

- Comparar código, SHA, imagem, arquivos montados, ambiente, destino e esquema de `executor.py`, `leitura_diaria.py`, `historico.py` e do serviço efetivamente responsável pela recuperação de cadastro. Conferir a separação de homologação e produção e identificar todos os escritores de `pedidos` e `janelas`.
- Verificar se a conexão vai diretamente ao PostgreSQL, conforme `provisionar.py`, sem multiplexação de sessões. A checagem do PID ajuda a detectar divergências, mas não substitui essa conferência. Não usar esta versão com pool de transações. Conferir se os demais escritores respeitam a chave `pet-pedidos` e se os limites de inatividade permitem a duração da coleta.
- Em homologação isolada, executar `python hub/tests/run_docker_hml.py --build --pytest` com as dependências do workflow do Hub. O teste `hub/tests/test_pets_executor.py` usa um esquema temporário exclusivo e simula o HTTP. Conferir concorrência, retomada, perda de resposta, erro de conexão e reversão da transação.
- Antes da promoção, registrar a versão anterior, o plano de reversão e o saldo por janela. Comparar os IDs da fila de atendimentos com os recibos seguintes e medir entradas, baixas e idade da pendência mais antiga. Investigar separadamente falha de origem, bloqueio SQL e cadastro sem vínculo. Não concluir que a fila comercial foi resolvida com base apenas no recibo da coleta.
