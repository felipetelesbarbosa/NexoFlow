# NexoFlow 1.5.64

O **NexoFlow Windows** integra Weni e a API FarmaLíder nos segmentos FarmaLíder e Pets Líder. O Analytics prepara os dados para o Data Studio e publica no **PostgreSQL privado da VPS** quando esse destino está ativado no perfil. O Looker Studio lê as revisões confirmadas pela API leitora via conector Apps Script.

O NexoFlow identifica pedidos registrados na API **independentemente de terem sido feitos por conversa na Weni, ligação telefônica ou outro atendimento externo**. A rotina Weni faz a correspondência com os contatos e retroalimenta a base com os dados disponíveis, propondo criar os cadastros ausentes com identidade e pedido validados. Nos aplicativos individuais, a aplicação segue a revisão solicitada; no Noturno, ela é automática. O canal específico da compra só é informado quando há evidência: estar na API não prova que o pedido veio da Weni ou de uma ligação.

[Baixar instalador 1.5.64](https://github.com/felipetelesbarbosa/NexoFlow/releases/download/v1.5.64/NexoFlow-Setup-1.5.64.zip) · [Homologação da ds136](docs/CONVERSAS%20DIARIAS%20WENI.md) · [Documentação](docs/README.md) · [Histórico de mudanças](CHANGELOG.md)

A partir da 1.5.48, o NexoFlow encontra o XLSX de Salas da Weni em Downloads ou em `importacoes` e lê as datas dos atendimentos. O Analytics e o Noturno FARMA também podem usar a API Weni Flows quando o arquivo está indisponível. Atualize o Windows escolhendo **Atualizar mantendo dados**. [Release oficial](https://github.com/felipetelesbarbosa/NexoFlow/releases/tag/v1.5.64) · [Configuração da atribuição comercial](docs/META%20ADS%20NATIVO.md#m%C3%A9tricas-da-p%C3%A1gina-an%C3%BAncios-em-produ%C3%A7%C3%A3o)

O publicador e o leitor PostgreSQL do Data Studio FARMA estão implantados na VPS comercial. Consulte o guia operacional para conferir a versão do Windows, a revisão READY ativa e a fonte efetiva de cada página do Looker. [Contrato Meta e Weni](docs/DESTINOS%20META%20WENI.md)

## Onde encontrar cada informação

| Se você procura | Abra |
| --- | --- |
| Instalação, comandos e perfis do Windows | [Documentação dos aplicativos](docs/README.md#uso-dos-aplicativos) |
| Responsáveis pelas rotinas, agendas e pendências confirmadas | [Auditorias](docs/auditoria/README.md) |
| Regras de negócio e contratos que orientam mudanças | [Base Mestre](docs/planejamento/DIRETRIZES_E_CONHECIMENTO_NEXOFLOW.md) |
| Releases e verificação dos pacotes | [Versionamento](docs/VERSIONAMENTO.md) |

## Operação com PostgreSQL na VPS

Consulte o [estado operacional e roteiro Windows → VPS → Looker](docs/OPERACAO_WINDOWS_VPS.md) antes de alterar perfil, instalar uma versão ou trocar uma fonte. A publicação Windows e a leitura do Looker têm credenciais e destinos próprios. A carga no PostgreSQL, a ativação por perfil e a troca das fontes do relatório são etapas independentes. O modo Sheets permanece disponível para instalações legadas e reversão explícita. Veja o [contrato de armazenamento](docs/MIGRACAO%20WINDOWS%20POSTGRESQL%20DATA%20STUDIO.md) e o [mapa PostgreSQL](docs/ESTRUTURA%20POSTGRESQL%20DATA%20STUDIO.md).

O [inventário real e roteiro do relatório FARMA](docs/ROTEIRO%20INVENTARIO%20FARMA%20POSTGRESQL.md) preservam as 37 fontes e cinco mesclagens; registram os aliases ainda sem substituição direta e a conferência de TOTAL/MES/ANO, anúncios e moeda. Não confundir disponibilidade do armazenamento com migração das fontes do painel.

## Referência do piloto BI_Itens FARMA

O piloto de itens usa um contrato e uma visão próprios. Consulte o [guia do piloto](docs/BI%20ITENS%20POSTGRESQL%20FARMA.md) para manutenção desse ambiente.

## Componentes

| Aplicativo | Para que serve |
| --- | --- |
| **NexoFlow Noturno** | Executa Weni, Analytics e Recompra sem confirmação humana, com auditoria automática e relatório final. |
| **NexoFlow Weni** | Retroalimenta contatos e pedidos da API na Weni, incluindo compras externas; atualiza grupos e trata duplicados após revisão. |
| **NexoFlow Analytics** | Sincroniza a base, acumula o histórico de pedidos e publica no destino configurado para o perfil. |
| **NexoFlow Planilha** | Revalida exports de contatos e conversas para atualizar Weni ou Analytics. |
| **NexoFlow Recompra** | Mantém a elegibilidade da Recompra FarmaLíder D+25 e Pets Líder D+30; os envios ficam na campanha Weni. |
| **NexoFlow Terminal** | Oferece comandos, consultas e diagnóstico pelo comando `nexo`. |

## NexoFlow Hub, Central e Métricas

Em 03/12/2026, os recibos da FarmaLíder registram Anúncios e Métricas em produção e uma execução parcial da Recompra com gravações confirmadas na Weni. A [auditoria operacional](docs/auditoria/2026-12-03/README.md) registra o alcance dessas evidências, o estado do Windows e as lacunas de implantação. O [guia do Hub](hub/README.md) também preserva o procedimento do piloto Linux em Docker.

## Instalar e configurar

1. Baixe e extraia todo o ZIP do instalador. Execute **NexoFlow Setup.exe**.
2. Configure suas credenciais em `C:\NexoFlow\secrets_config.py` usando [o modelo](configuracao/secrets_config.example.py).
3. Para a VPS, configure a credencial privada da API publicadora do perfil e do ambiente conforme o [guia operacional](docs/OPERACAO_WINDOWS_VPS.md). Para instalações que mantêm o modo Sheets, siga a [configuração Google](docs/GOOGLE%20SETUP.md).
4. Abra **NexoFlow Terminal** e execute `nexo diagnostico` antes das cargas.

Requer Windows x64 e Python 3.11 ou superior, 64 bits. O Setup reutiliza o Python compatível existente e oferece download oficial com SHA-256 quando necessário. Veja [instalação e primeira configuração](docs/README%20INSTALACAO.md).

## Escolher o segmento

Abra o mesmo executável Weni, Analytics, Recompra, Planilha ou Noturno e escolha **[1] FarmaLíder** ou **[2] Pets Líder**. No Noturno, depois escolha incremental ou completa. O Terminal também permite selecionar a marca. Ambos executam a mesma sequência de conexão, auditoria e aplicação; credenciais, planilhas, revisões e estado permanecem separados. Para agendamentos, use `--perfil FARMA` ou `--perfil PET`; o Noturno também aceita `--incremental` ou `--full`.

Preencha `PERFIS["FARMA"]` e `PERFIS["PET"]` no arquivo local. Cada perfil tem seu próprio destino de publicação. Para a operação FARMA na VPS, siga o [checklist PostgreSQL](docs/OPERACAO_WINDOWS_VPS.md#conferir-o-windows-antes-de-uma-carga). No modo Sheets legado, configure os três IDs (Dashboard, Operação e Histórico) e confira o mapa `NexoFlow_Arquivos` de cada Dashboard. O NexoFlow recusa destinos Pets divergentes e token de outra organização. [Guia dos segmentos e fluxos](docs/SEGMENTOS%20E%20FLUXOS.md)

Pets usa `logs/PET/`, `importacoes/PET/`, `compra_recente` e `opt_in_marketing` com Sim/Não. Não exige maioridade. A Recompra usa **pedido_data D+30**; FarmaLíder usa **pedido_data D+25**. O filtro humano permanece exclusivo da FarmaLíder; pedidos Pets exigem segmento PET comprovado pela listagem ou pela consulta individual por CPF.

Para conferir apenas o grupo atual, execute `comandos/auditar_grupo_recompra.bat` no perfil desejado. A auditoria consulta a API sem modificar contatos e salva JSON/CSV privado. Consulta inconclusiva permanece pendente.

## Novos departamentos e segmentos

O NexoFlow já tem arquitetura organizada por perfis para inclusão de novos departamentos e segmentos. A habilitação inclui registrar o novo perfil nos seletores e configurar organização Weni, credenciais, API autorizada, destino de armazenamento por perfil, campos, fluxos e regras próprias, com validação antes de ativar. Os perfis operacionais disponíveis nesta versão são **FARMA** e **PET**.

## Primeira carga e atualização completa

Execute nesta ordem, revisando e confirmando os relatórios solicitados:

1. **Weni:** carga completa em `comandos/atualizar_weni_carga_completa.bat`.
2. **Planilha, quando houver exports:** siga o menu do importador e confira o perfil e o destino do Analytics antes de aplicar.
3. **Analytics:** carga completa em `comandos/executar_carga_completa.bat`.
4. **Recompra:** gere a revisão, confira as pendências e confirme a aplicação.
5. **Analytics:** sincronização incremental; depois atualize os dados no Data Studio.

Para percorrer essa sequência com os exports, coloque `Conversas_Delivery.xlsx` e `Contatos_Delivery.xlsx` em `importacoes/` (Farma) ou `importacoes/PET/` (Pets) e execute `comandos/atualizar_tudo.bat`. As confirmações continuam sendo solicitadas durante o fluxo.

Para executar durante a madrugada, use **NexoFlow Noturno**. A partir da 1.5.5, FARMA e PET podem executar simultaneamente; duas cargas do mesmo segmento permanecem bloqueadas. Veja [execução automática e agendamento](docs/NOTURNO.md).

Na rotina diária, use os atalhos Weni, Recompra e Analytics conforme necessário. Os componentes que oferecem quatro partes mantêm seus próprios manifestos e limites. No Noturno, o menu é incremental ou completo 100%; o percentual do publicador histórico é uma opção separada do Terminal, descrita no guia do Analytics. Consulte o [guia de operação](docs/Documentacao%20NexoFlow.md).

## O que considerar nos resultados

- Pedidos e valores dependem da confirmação na API FarmaLíder. Cancelados, inclusive pedidos oficialmente sem itens, ficam fora das vendas e da Recompra.
- No perfil FARMA, o recorte é da farmácia: pedidos mistos mantêm somente produtos humanos; pedidos apenas pet ou veterinários são excluídos.
- O histórico é acumulado nas coletas dos dois segmentos, inclusive pedidos de clientes ainda ausentes na Weni. Pedidos observados ficam guardados localmente até a entrega idempotente ao destino configurado. O último pedido da API não comprova todas as compras anteriores nem compras intermediárias não observadas.
- A rotina Weni propõe criar clientes da API com pedido validado e identidade única, preenchendo nome, telefone e campos disponíveis. Sem telefone, o cadastro pode ficar sem canal de contato. CPF inválido sem vínculo independente, conflito cadastral e resposta incerta ficam pendentes; não são criados consentimentos nem inclusões em grupos.
- A Weni mantém o pedido mais recente. O histórico de pedidos distintos alimenta o dashboard pelo destino do perfil. Um pedido vindo da API não comprova que foi feito pelo WhatsApp ou pela Weni.
- Na operação FARMA com a VPS, o Windows publica os dados de operação, histórico e dashboard pela API privada. O Looker Studio lê as fontes migradas pelo conector Apps Script. Os perfis em modo legado podem usar [três arquivos do Sheets](docs/planilhas_separadas.md).
- Nos atalhos individuais, revise as propostas de Weni, Planilha e Recompra antes de aplicar. Carga parcial exige conferir o log e as pendências antes de prosseguir.

## Capacidade das planilhas no modo legado

As continuações automáticas no Meu Drive exigem autorização Google local. O Data Studio precisa do conector privado e de uma troca inicial de fontes para somar as partes. Veja [configuração e limites](docs/CONTINUACOES.md); a instalação não muda o dashboard automaticamente.

## Versões e atualizações

O NexoFlow **1.5.44** foi publicado em 18/11/2026, 08:46:25 (America/Fortaleza) com a correção do Setup para falhas transitórias de proxy. [Release](https://github.com/felipetelesbarbosa/NexoFlow/releases/tag/v1.5.44) · [Commit](https://github.com/felipetelesbarbosa/NexoFlow/commit/69ac78e1b7d31a4d723ea79555f5cfb8fe805987) · [CI e pacotes](https://github.com/felipetelesbarbosa/NexoFlow/actions/runs/44294204863) · [CodeQL](https://github.com/felipetelesbarbosa/NexoFlow/actions/runs/44294204798) · [Publicação](https://github.com/felipetelesbarbosa/NexoFlow/actions/runs/44297634663).

A 1.5.43 usa o Flows v2 para as conversas diárias FARMA com a credencial do perfil. Quem instalou o artefato de homologação anterior deve atualizar pelo Setup da release em Preserve.

O NexoFlow **1.5.43** foi publicado em 18/11/2026, 03:11:43 (America/Fortaleza). [Release](https://github.com/felipetelesbarbosa/NexoFlow/releases/tag/v1.5.43) · [Commit](https://github.com/felipetelesbarbosa/NexoFlow/commit/35764b7e1333bc6dc1fc2f45e5a54302c92c20b7) · [CI e pacotes](https://github.com/felipetelesbarbosa/NexoFlow/actions/runs/44246909363) · [CodeQL](https://github.com/felipetelesbarbosa/NexoFlow/actions/runs/44246909339) · [Publicação](https://github.com/felipetelesbarbosa/NexoFlow/actions/runs/44249465667).

O NexoFlow **1.5.42** foi publicado em 17/11/2026, 20:52:15 (America/Fortaleza). [Release Windows](https://github.com/felipetelesbarbosa/NexoFlow/releases/tag/v1.5.42) · [Evidências e hashes](docs/VERSIONAMENTO.md).

## Distribuição e responsabilidades

O Setup instala os aplicativos Windows. Para atribuir uma tarefa comercial a um executor, consulte o proprietário vigente por destino e segmento, a revisão confirmada e o último recibo. Veja a [auditoria de responsabilidades](docs/auditoria/2026-12-03/operacao.md) e o [planejamento](docs/planejamento/README.md).

## Referências

O código fica em [app/](app/README.md), os comandos Windows em [comandos/](comandos/README.md) e os modelos em [configuracao/](configuracao/README.md). Os guias por assunto estão em [docs/](docs/README.md).

[Weni](docs/README%20WENI.md) · [Planilha](docs/README%20DELIVERY.md) · [Recompra](docs/README%20RECOMPRA.md) · [Terminal](<docs/README TERMINAL.md>) · [Google Sheets](docs/GOOGLE%20SETUP.md) · [Data Studio](docs/DATA%20STUDIO.md)

O projeto é distribuído sem chaves, tokens ou credenciais. Use os seus próprios acessos e mantenha-os privados. Consulte [Segurança](SECURITY.md).

## Organização do repositório

Os executáveis de referência ficam em `native_launcher/prebuilt/`; os pacotes oficiais recompilam os aplicativos e mantêm os caminhos de instalação. Dependências opcionais e de desenvolvimento ficam em `dependencias/`. `pyproject.toml`, `pyrightconfig.json` e `requirements.txt` permanecem na raiz para as ferramentas Python.

A integração dos dois segmentos usa produção. A leitura da base completa pode aguardar até 10 minutos por tentativa; consultas individuais mantêm 90 segundos. Quando necessário, o NexoFlow consulta o CPF e exige confirmação do segmento antes de usar os dados.

Os três IDs de planilha podem ser configurados em cada perfil do `secrets_config.py`: Dashboard, Operação e Histórico. O mapa `NexoFlow_Arquivos`, quando existir, deve coincidir com esses IDs. Consulte o relatório de cada execução: HTTP 200 não dispensa a validação do conteúdo e do segmento.

## Anúncios Meta e IA Manager

O Weni consulta eventos oficiais CTWA para completar e conferir os campos de anúncios de FARMA e PET. Oscarzinho e Lili podem tentar o preenchimento imediato; o NexoFlow reconcilia os dados disponíveis sem depender da decisão do agente. Analytics leva os campos à Base_Contatos e aos pedidos, e atualiza BI_Ads; o Noturno usa as mesmas etapas. Confira [regras, limites e instruções dos agentes](docs/RASTREAMENTO_META.md).

### Coleta nativa de anúncios Meta

O Analytics e o Noturno consultam a Marketing API diretamente com o cliente nativo do NexoFlow. Para habilitar a coleta, configure o perfil e confira as contas permitidas no arquivo privado `credentials/mcp/meta_ads_credentials.json`. O Setup 1.5.42 retira o servidor MCP local e os auxiliares do Codex CLI da distribuição. [Configuração e revisão da integração Meta](docs/META%20ADS%20NATIVO.md).

## Histórico paginado e LTV observado

No Terminal, use `nexo historico` ou a opção 10. Consulte [operação, retomada e limites](docs/HISTORICO%20PEDIDOS.md). A coleta preserva compras oficiais sem Weni e não dispara Recompra; o vínculo com contatos exige prova de identidade. O [guia de histórico do Hub](hub/HISTORICO.md) descreve o contrato do ensaio em homologação. O [inventário auditado](docs/auditoria/2026-12-03/README.md) identifica os caminhos com evidências de execução.
