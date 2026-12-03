# Meta Ads do Grupo Líder no NexoFlow Métricas

O levantamento de 03/12/2026 identificou 1.055 campanhas, 1.252 conjuntos e 1.388 anúncios associados. Dez campanhas foram identificadas pela busca explícita de arquivadas. As exportações acumulam 22/11/2024 a 03/12/2026. Antes de 22/11/2024, o investimento e as impressões continuam sem cobertura comprovada. O inventário pesquisável por ID, os números comerciais e as evidências por cartão estão no [catálogo privado de Operações](https://github.com/felipetelesbarbosa/NexoFlow-Operacoes/tree/main/referencias/meta-ads/2026-12-03).

## Conferir da campanha até o atendimento

| Pergunta | Evidência que responde |
| --- | --- |
| Qual é a entidade? | Usar os IDs oficiais em texto e seguir anúncio → conjunto → campanha. No Excel, o ID perdeu precisão. Para recuperar a correspondência, confrontar nome literal e ID arredondado com a API e exigir um único candidato. |
| Qual é a marca? | Conferir a página autora do criativo e o destino de cada anúncio. A sigla MGZ sugere Magazan; preservar a distinção de Magazan Casa. Nome de campanha, objetivo e botão são pistas distintas. Verificar marcas conflitantes por anúncio. |
| Qual é o objetivo? | Ler o objetivo oficial da campanha e a otimização no conjunto. A unidade da coluna Resultados depende da métrica selecionada na Meta. |
| Quais aplicativos a peça oferece? | Consultar o destino do conjunto, o botão e os links do criativo. Visita ao perfil do Instagram, Direct e posicionamento da impressão são dimensões diferentes. |
| Qual linha o cartão oferece? | Consultar o endereço principal e cada elemento de `child_attachments[].link`. Preservar posição e número explícito. Um link genérico de compartilhamento pode omitir o telefone. |
| Onde a conversa entrou? | Conferir o evento e o canal receptor na Weni no horário do atendimento. O cadastro atual de números por projeto também precisa de evidência de vigência para uso histórico. |

A consolidação identificou 1.032 campanhas com página ou destino que sustenta a marca, seis sugeridas somente pelo nome e 17 em conferência. A triagem anterior tinha 1.033 classificadas e 22 em revisão. A diferença líquida é de cinco campanhas; a comparação por ID entre essas classificações continua pendente.

Na V Corrida Líder, sete anúncios saíram pela página Supermercados Líder e um pela FarmaLíder. Investimento e conversas estão agregados na campanha. Somente dados por anúncio ou evidência histórica compatível permitem distribuir esses valores por segmento. No arquivo com destinos, usar o subtotal de cada campanha ou a linha única sem detalhamento. Somar também as linhas de destino duplicaria os totais.

Dos conjuntos consultados, 27 ofereciam exclusivamente Direct, dez WhatsApp, seis Messenger e 33 combinações desses aplicativos. Em três anúncios, o telefone estava no cartão e diferia dos números cadastrados nos projetos Delivery da Weni no dia da consulta. Cada um desses vínculos serve para pesquisar o número anunciado. A entrega de uma conversa específica exige o registro de entrada.

## Conferir os links de uma página de criativos

Execute a partir da raiz do projeto com uma página JSON privada já obtida em leitura. No conector Meta, solicite `id`, `link_url` e `child_attachments`. No formato Graph, use `object_story_spec.link_data` com os cartões. Inclua todos esses campos quando disponíveis.

```sh
python scripts/conferir_destinos_criativos_meta.py < criativos.json > destinos-privados.json
```

A saída contém o ID textual do criativo e os números oferecidos, com a posição de cada cartão. URLs e parâmetros de mensagem ficam fora da saída. Uma lista vazia indica ausência de telefone verificável nos campos recebidos. Se houver próxima página, confira-a antes de concluir o inventário. O procedimento é de leitura e funciona offline.

## Conferir os indicadores comerciais

1. Vincule a abertura da conversa ao anúncio pela evidência individual da Weni. Para FarmaLíder, conte as **168 horas a partir da abertura**. Confira a identidade e o pedido oficial válido, deduplicando pelo ID do pedido.
2. Use a mesma revisão, período, moeda e cobertura para somar receita atribuída e investimento elegível. O CPA divide o investimento pelos pedidos atribuídos. O ROAS divide a receita atribuída pelo investimento elegível.
3. Para CAC, conte compradores distintos cuja **primeira compra válida em todo o histórico** foi atribuída dentro da janela. Compras anteriores identificam recorrência. Com cobertura incompleta, apresente **Histórico de compras incompleto**. Com cobertura completa e zero novos clientes, o CAC fica sem cálculo por denominador zero.
4. Diferencie uma leitura completa com investimento zero de uma coleta parcial. A existência da campanha, do botão ou do número no cartão é insuficiente para reconhecer pedidos, preencher CAC ou recalcular uma READY.

As regras comerciais acima têm como referência a [implementação de atribuição](https://github.com/felipetelesbarbosa/NexoFlow/blob/0a1ed8585b537c3018d250e7a2856593c7f4efd6/app/meta_ads_attribution.py#L591-L664) e o [guia do Hub da mesma revisão](https://github.com/felipetelesbarbosa/NexoFlow/blob/0a1ed8585b537c3018d250e7a2856593c7f4efd6/hub/COLETAS_AGENDADAS_FARMA.md#L35-L41). Para validar resultados produtivos, confira o SHA implantado e o recibo da revisão.
