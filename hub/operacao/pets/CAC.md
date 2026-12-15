# CAC do PET em homologação

O módulo [cac.py](cac.py) fornece a guarda do produtor, o DDL da restrição e a leitura do cartão e das compras. A [regressão em PostgreSQL](../../tests/test_pets_cac.py) usa dados fictícios. O leitor instalado `pets_anuncios.py`, a consulta de mídia, o escritor e as definições privadas da base PET estão fora deste checkout. A integração com esses componentes e o aceite do painel continuam pendentes.

## Janela e migração na cópia

1. Confirme a origem PET do clique, da abertura e do pedido, com a mesma prova de canal e titular exigida pelo produtor. Antes de gravar, passe as três linhas normalizadas do mesmo corte para `validar_origem(recibo=..., midia=..., pedido=...)`. A guarda exige o segmento PET, a mesma revisão e geração, identificadores válidos, o intervalo de cliques e a coleta após ou no instante da emissão. Ela aplica `dentro_da_janela(clique, abertura, emissao)` e rejeita divergências sem expor chaves. O clique pode coincidir com a abertura. A compra pode coincidir com a abertura ou com o limite de 168 horas decorridas desde o clique. A comparação usa instantes com fuso.
2. Na cópia isolada, confira o esquema de `meta_atribuicoes` e os nomes e tipos reais das três colunas (`timestamptz`). Gere o DDL com `restricao_sql(esquema, clique=coluna_clique, abertura=coluna_abertura, emissao=coluna_emissao)`. Os argumentos são nomes internos de coluna. O resultado é um objeto SQL do psycopg que não executa operações sozinho.
3. Em transação, confira as restrições existentes e o DDL gerado. Aplique a restrição aditiva `pet_clique_168h` à cópia e valide com `ALTER TABLE` na mesma relação e `VALIDATE CONSTRAINT pet_clique_168h`. O estágio `NOT VALID` já protege escritas novas. Antes da validação, o leitor também descarta os vínculos antigos fora da janela. Divergências exigem conferência e reversão da transação. Preserve as linhas, restrições anteriores e permissões.
4. Repita o caso de abertura quatro segundos após o clique. Confirme a compra em 168 horas e a rejeição em 168 horas e um segundo pelo produtor, pelo banco e nas leituras. Reverta a transação do ensaio e confira que as restrições de origem permanecem intactas.

## Adaptação das leituras

O chamador fornece três consultas internas em `FontesPet`, como no teste. Os nomes abaixo são os aliases de entrada do adaptador. A homologação deve identificar os campos correspondentes na projeção PET, inclusive em `pet_metricas.meta_pedidos_atribuidos` e nos pedidos oficiais. Preserve o papel de leitura, as restrições de acesso, uma única conta em BRL, seu fuso e sua política de atribuição por consulta. A Web só fornece valores de filtros. A origem e o SQL são definidos no serviço.

| Consulta | Contrato de entrada |
| --- | --- |
| Todas | `segmento`, `revisao` e `geracao` em texto. A revisão e a geração devem vir das fontes verificadas. |
| `recibo` | Um corte ativo para o intervalo de cliques `[inicio, fim)`. Use instantes com fuso, inclusive em `coletado_em`. `completa` é a prova de cobertura das fontes. `qtd_anuncios` e `qtd_pedidos` são as contagens inteiras independentes do recorte, antes do filtro de pesquisa. Use NULL quando faltarem. |
| `midia` | Para o mesmo `inicio` e `fim`, uma linha por anúncio com `campanha`, `conjunto` e `anuncio` em texto e `investimento_centavos` inteiro. |
| `pedidos` | Vínculos da revisão inteira, inclusive fora do período pesquisado. `pedido` e `comprador` são chaves privadas em texto, `anuncio` é o ID oficial, `clique`, `abertura` e `emissao` usam `timestamptz` e `receita_centavos` é inteira. Marque `confirmado` apenas com vínculo e pedido oficial válidos, titularidade, valor e emissão reconciliados. A falta exclusiva da chave de agrupamento `comprador` preserva o pedido confirmado. Divergência de titular exclui a atribuição. |

### Identidade e cobertura

Campanha, conjunto e anúncio usam de 1 a 25 algarismos ASCII com pelo menos um dígito diferente de zero. O leitor valida os três níveis antes de qualquer pesquisa. O campo `dimensoes_pendentes` indica os níveis sem conciliação. ID de anúncio inválido impede o crédito da venda e preserva o gasto comprovado. Se faltar apenas campanha ou conjunto, o cartão preserva a venda vinculada ao anúncio e informa cobertura parcial. A pesquisa exclui a venda do nível sem vínculo.

O produtor deve fornecer uma chave privada de agrupamento na forma canônica da fonte, ou NULL se não puder comprová-la. O adaptador recusa chaves vazias, com espaços ou caracteres de controle. Compara as demais exatamente, sem aparar ou converter maiúsculas. Uma chave recusada mantém os pedidos, a receita e o CPA, com compradores e CAC em análise. A chave nunca integra o retorno.

Na conferência de 13/12 a visão `pet_metricas.meta_pedidos_atribuidos` forneceu `pedido`, `anuncio`, `clique_em`, `abertura_em`, `conferido_em`, `comprador` e `receita` em centavos. A emissão observada veio de `meta_atribuicoes.emissao_validada`. Preserve o acesso restrito por projeção. A origem da geração, da revisão, das contagens independentes e da chave canônica exige conferência com o produtor ativo. O instante de conferência isolado não comprova esses campos.

Use `consultar(db, fontes, revisao=..., geracao=..., inicio=..., fim=...)` para o cartão. Repita os mesmos parâmetros nas buscas com `nivel` igual a `campanha`, `conjunto` (também recebido como `grupo`) ou `anuncio` e o ID em `codigo`. A consulta fixa um único corte por resposta. Se a revisão ou a geração tiver mudado, descarte a pesquisa e atualize o cartão. O retorno traz totais em centavos, CAC e CPA em reais, ROAS como razão e até 100 compras sem as chaves privadas. `truncado` indica um detalhe limitado.

Exiba os subtotais com aviso se `completa` for falsa. Sem prova independente de encerramento da janela, o adaptador considera o período parcial até a coleta alcançar o fim exclusivo mais 168 horas. Não apresente NULL como zero. O ensaio de reentrega idêntica testa a leitura. A identificação da carga agendada e a reconciliação de gravação após resposta incerta exigem prova no escritor efetivo. Na cópia, teste o retorno do escritor, da restrição, da visão e do leitor em conjunto.

### Gastos sem identidade

Na mesma revisão, geração e período, repetições idênticas de um anúncio identificado contam uma vez. Linhas sem ID válido e com mesmo conjunto, campanha e valor podem corresponder a gastos distintos. Quando não há prova para distingui-las, `investimento_centavos` fica nulo. O campo `subtotal_identificado_centavos` permite exibir somente o gasto já comprovado, com legenda de cobertura parcial. Sem identificação segura, `investimento_ambiguo` bloqueia CAC, CPA e ROAS no recorte afetado. Um valor ausente não representa gasto zero.

Mantêm-se os pedidos comprovados e a receita. A consulta de um anúncio específico com identidade e investimento seguros preserva sua própria base de cálculo. Exigir o mesmo resultado na leitura do cartão e da pesquisa, conferir o escritor da mídia, permissões e recibo do corte antes de ativar o leitor. Nunca usar o subtotal parcial como se fosse o custo integral.
