# Incremental FARMA de homologação

A árvore de manutenção já converte erros conhecidos de fonte em recibo parcial. Esta revisão protege a reentrega do mesmo ID e a resposta perdida após gravação. A consulta de recibo exige escopo de homologação, identidade e fase coincidentes. Duplicidade, falha de banco e falha interna continuam como erro técnico. Uma nova tentativa da fonte exige outro ID. Não gravar texto da exceção.

Para o serviço antigo com SHA-256 de hybrid_service.py igual a 75d6c5d58bee6cda773523ba436da0821aa69e76ac3d439d35c9a5296a30fd03, use exclusivamente a adaptação de arquivo isolado do pacote de 14/12, em cópia. Preserve o módulo de reconciliação instalado e confira a assinatura de save_receipt e os campos de recibos_n8n. A causa da ocorrência natural não foi identificada.

Execute os testes test_hybrid_receipt_hml.py e test_hybrid_reconciliation.py sem rede e com banco descartável. Prove consulta por ID, falha parcial sem baixa, repetição com UUID único e nova rodada com outro ID. Confirme a escrita do resumo no volume de homologação. Para reverter, volte à imagem reservada com a mesma fila e os recibos preservados. Não aplicar à Conciliação de produção ou ao Histórico.

O teste de falha na exportação produz HTTP 503 depois do commit SQLite. Confere o único recibo via GET, reabre a aplicação no mesmo volume e repete o POST com o mesmo ID. O resumo deve reaparecer com o UUID original, sem outra consulta à fonte. Só o ID seguinte inicia nova leitura. Um 503 sem recibo confirmado exige diagnóstico separado. A resposta HTTP sozinha não comprova o commit nem a causa da ocorrência real.
