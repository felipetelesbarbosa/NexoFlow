import { Waypoints } from "lucide-react";

type Integration = {
  name: string;
  description: string;
  status: string;
  method?: string;
  coverage?: string;
};

const shared = {
  farma: { name: "API FarmaLíder", description: "Consulta de clientes, pedidos, itens e histórico." },
  flows: { name: "API Weni Flows", description: "Contatos, mensagens, campos, grupos e eventos." },
  chats: { name: "API Weni Chats", description: "Leitura de salas e atendimentos." },
  insights: { name: "Weni Insights", description: "Consulta de indicadores de conversas e atendimento." },
  meta: { name: "Meta Ads API", description: "Consulta de campanhas, anúncios, investimento e desempenho." },
  google: {
    name: "Google Ads API",
    description: "Consulta prevista de campanhas, investimento e conversões das contas de Google Ads dos segmentos para análise de BI no NexoFlow Métricas.",
  },
  publisher: { name: "API publicadora do PostgreSQL", description: "Envio de lotes e confirmação da revisão publicada no PostgreSQL privado." },
};

const catalog: { title: string; description: string; sources: Integration[] }[] = [
  {
    title: "NexoFlow Hub · Nuvem",
    description: "As consultas agregadas cobrem os recibos disponíveis para o ambiente e o segmento selecionados.",
    sources: [
      { name: "API do Hub", status: "Monitorada por chamada", description: "Execuções e consultas do Hub. A aba Consumo exibe rota, horário, código HTTP e latência das chamadas instrumentadas." },
      { name: "Webhook Weni", status: "Monitorado por chamada", description: "Entregas de eventos da Weni ao Hub. A aba Consumo exibe as requisições registradas e seus códigos HTTP." },
      { ...shared.farma, status: "Monitoramento parcial", coverage: "Os recibos medem consultas HTTP e respostas 5xx no recorte disponível. A cobertura de pedidos depende da conciliação." },
      { ...shared.flows, status: "Monitoramento parcial", coverage: "Consultas HTTP e contatos consultados quando há contadores nos recibos." },
      { ...shared.chats, status: "Monitoramento parcial", coverage: "Consultas HTTP agregadas nas coletas cobertas pelos recibos." },
      { ...shared.insights, status: "Acompanhado por execução", method: "HTTP e fluxos MCP para avaliações", coverage: "Execuções e checkpoints por janela." },
      { ...shared.publisher, status: "Acompanhada por revisão READY" },
      { name: "API leitora do PostgreSQL", status: "Acompanhada por revisão READY", description: "Serve a revisão publicada para o NexoFlow Métricas." },
      { name: "n8n", status: "Acompanhado por execução", description: "Agendamentos, estados, tentativas e recibos das rotinas do Hub." },
      { ...shared.meta, status: "Acompanhada por coleta", coverage: "Rotinas horárias e cobertura de veiculação e atribuição conforme a evidência disponível." },
      { ...shared.google, status: "Aguardando conexão" },
      { name: "iFood", status: "Aguardando infraestrutura e dados", description: "A integração de dados aguarda infraestrutura e conexão com a origem." },
    ],
  },
  {
    title: "NexoFlow Windows · Local",
    description: "As execuções locais podem ser conferidas nos logs do aplicativo. Os contadores dessa instalação ficam fora da aba Consumo.",
    sources: [
      { ...shared.farma, status: "Conforme o perfil local" },
      { ...shared.flows, status: "Conforme o perfil local" },
      { ...shared.chats, status: "Conforme o perfil local" },
      { ...shared.insights, status: "Conforme o perfil local", method: "HTTP direto no coletor FARMA quando habilitado" },
      { ...shared.meta, status: "Conforme o perfil local" },
      { ...shared.google, status: "Aguardando conexão", coverage: "Integração prevista no perfil local." },
      { ...shared.publisher, status: "Conforme o perfil local" },
    ],
  },
];

export function ApiCatalog() {
  return (
    <section className="panel api-card api-coverage" aria-labelledby="api-catalog-title">
      <h2 id="api-catalog-title">Catálogo de APIs do NexoFlow</h2>
      <p>Confira os contadores disponíveis por fonte na aba Consumo.</p>
      {catalog.map(({ title, description, sources }) => (
        <div key={title}>
          <h3>{title}</h3>
          <p>{description}</p>
          <ul>{sources.map(({ name, description, status, method, coverage }) => (
            <li key={name}>
              <Waypoints size={17} aria-hidden="true" />
              <div>
                <strong>{name}</strong>
                <p>{description}</p>
                {method && <p><small>{method}</small></p>}
                {coverage && <p><small>{coverage}</small></p>}
              </div>
              <span>{status}</span>
            </li>
          ))}</ul>
        </div>
      ))}
      <p>Monitoramento de recursos e backup em <a href="#infraestrutura">Infraestrutura</a>.</p>
    </section>
  );
}
