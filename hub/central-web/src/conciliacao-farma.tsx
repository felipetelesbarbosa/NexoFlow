import { useEffect, useState } from "react";
import type { Ambiente } from "./resumo";

type Rodada = {
  recibo: string;
  origem: string;
  ambiente: Ambiente;
  estado?: string;
  corte_belem: string;
  execucao_n8n?: string;
  paginas_lidas?: number;
  http_origem?: number;
  pedidos_conciliados?: number;
  pedidos_recuperados?: number;
  pedidos_atualizados?: number;
  tickets_reconferidos?: number;
  casos_ambiguos?: number;
  proxima_pagina?: number;
  paginas_confirmadas?: number;
  paginacao_completa?: boolean;
  consultas_api: Record<string, number>;
  pendencias?: Record<string, number>;
};
type Resumo = {
  rodadas: Partial<Record<"coleta" | "incremental" | "historico" | "analytics" | "meta", Rodada>>;
  janelas_pendentes: number;
  publicacao?: { revision: string; version: number; state: string; manifest_hash: string };
};
const nomes = { coleta: "Coleta de atendimentos", incremental: "Incremental", historico: "Histórico oficial", analytics: "Leitura financeira", meta: "Leitura de Anúncios" };
const numero = new Intl.NumberFormat("pt-BR");
const horario = new Intl.DateTimeFormat("pt-BR", { timeZone: "America/Belem", dateStyle: "short", timeStyle: "short" });
const consultas = { chats_http: "Chamadas HTTP Weni Chats", contatos: "Contatos Weni", clientes_por_cpf: "Último pedido por CPF", cadastro: "Diretório FARMA", farmalider_http: "Chamadas HTTP FarmaLíder" };
const motivosColeta: Record<string, string> = {
  WENI_CHATS_CONFIGURACAO: "Configuração do Weni Chats inválida",
  WENI_CHATS_TRANSPORTE: "Acesso de leitura ao Weni Chats indisponível",
  WENI_CHATS_REDE: "Falha de rede no Weni Chats",
  WENI_CHATS_HTTP: "Falha na resposta do Weni Chats",
  WENI_CHATS_DADOS_INVALIDOS: "Resposta do Weni Chats inválida",
  WENI_CHATS_PAGINACAO_INVALIDA: "Cursor ou filtros de paginação inválidos",
  WENI_CHATS_PAGINACAO_DESTINO_DIVERGENTE: "Destino de paginação divergente",
  WENI_CHATS_PAGINACAO_REPETIDA: "Cursor de paginação repetido",
  WENI_CHATS_LIMITE_PAGINAS: "Limite de leitura atingido",
};

export function ConciliacaoFarma({ ambiente }: { ambiente: Ambiente }) {
  const [dados, setDados] = useState<Resumo | null>(null);
  const [erro, setErro] = useState(false);
  useEffect(() => {
    const ctrl = new AbortController();
    fetch("/api/central/v1/conciliacao-farma?ambiente=" + ambiente, { signal: ctrl.signal, cache: "no-store" })
      .then((result) => {
        if (!result.ok) throw new Error("Consulta indisponível");
        return result.json();
      })
      .then(setDados)
      .catch(() => { if (!ctrl.signal.aborted) setErro(true); });
    return () => ctrl.abort();
  }, [ambiente]);
  const items = dados && Object.entries(nomes).flatMap(([etapa, nome]) => {
    const rodada = dados.rodadas[etapa as keyof Resumo["rodadas"]];
    return rodada ? [{ nome, rodada }] : [];
  });
  return <section className="panel operation-panel" aria-labelledby="conciliacao-farma-title">
    <h2 id="conciliacao-farma-title">Conciliação FarmaLíder</h2>
    {erro ? <p role="alert">Não foi possível consultar os recibos.</p> : !dados ? <p role="status">Consultando recibos…</p> : !items?.length ? <p>Sem recibo de conciliação neste ambiente.</p> : <>
      <p>{ambiente === "producao" ? "Produção" : "Homologação"} · {numero.format(dados.janelas_pendentes)} janelas pendentes</p>
      {items.map(({ nome, rodada }) => <details key={rodada.recibo}>
        <summary>{nome} · {rodada.origem === "windows" ? "Windows" : "Hub"} · {horario.format(new Date(rodada.corte_belem))} (Belém)</summary>
        <dl>
          {rodada.pedidos_conciliados != null && <><dt>Pedidos conciliados no Incremental</dt><dd>{numero.format(rodada.pedidos_conciliados)}</dd></>}
          {rodada.pedidos_recuperados != null && <><dt>Pedidos recuperados no histórico</dt><dd>{numero.format(rodada.pedidos_recuperados)}</dd></>}
          {rodada.pedidos_atualizados != null && <><dt>Pedidos atualizados</dt><dd>{numero.format(rodada.pedidos_atualizados)}</dd></>}
          {rodada.tickets_reconferidos != null && <><dt>Atendimentos reconferidos no histórico</dt><dd>{numero.format(rodada.tickets_reconferidos)}</dd></>}
          {rodada.casos_ambiguos != null && <><dt>Casos ambíguos</dt><dd>{numero.format(rodada.casos_ambiguos)}</dd></>}
          {rodada.paginacao_completa != null && <><dt>Cobertura do recorte</dt><dd>{rodada.paginacao_completa ? "Páginas confirmadas" : "Dados parciais"}</dd></>}
          {rodada.paginas_confirmadas != null && <><dt>Checkpoint do histórico</dt><dd>{rodada.paginas_confirmadas} páginas confirmadas{!rodada.paginacao_completa && ` · Retomar na página ${rodada.proxima_pagina}`}</dd></>}
          {rodada.paginas_lidas != null && <><dt>Páginas lidas no Chats</dt><dd>{numero.format(rodada.paginas_lidas)}</dd></>}
          {rodada.paginas_lidas != null && rodada.estado === "parcial" && <>
            <dt>Pendência da coleta</dt><dd>{Object.keys(rodada.pendencias ?? {}).map((motivo) => motivosColeta[motivo] ?? "Coleta não confirmada").join(", ")}{rodada.http_origem != null && ` (HTTP ${rodada.http_origem})`}</dd>
          </>}
          {Object.entries(rodada.consultas_api).map(([origem, total]) => <div key={origem}>
            <dt>{consultas[origem as keyof typeof consultas] ?? "Consultas"}</dt><dd>{numero.format(total)}</dd>
          </div>)}
          {rodada.estado && <><dt>Resultado da rodada</dt><dd>{rodada.estado.replaceAll("_", " ")}</dd></>}
          <dt>Recibo da etapa</dt><dd><code>{rodada.recibo}</code></dd>
          {rodada.execucao_n8n && <><dt>Execução no n8n</dt><dd><code>{rodada.execucao_n8n}</code></dd></>}
        </dl>
      </details>)}
      {dados.publicacao && <p>Recibo comercial {dados.publicacao.state} · Revisão {dados.publicacao.version} · <code>{dados.publicacao.revision}</code></p>}
    </>}
  </section>;
}
