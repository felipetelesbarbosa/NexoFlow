import { type ReactNode, useEffect, useRef, useState } from "react";
import { ArrowUpRight, Banknote, CalendarDays, Package, Printer, ShoppingBag, Truck } from "lucide-react";
import { dataLocal } from "./resumo";
import { estadoDia, type CoberturaDia } from "./cobertura-vendas";
import "./metricas.css";

type Totais = {
  pedidos: number;
  produtos_centavos: number;
  frete_centavos: number;
  faturamento_centavos: number;
};
type Dia = Totais & { data: string };
type Periodo = { inicio: string; fim: string };
type Segmento = "FARMA" | "PET";
export type Vendas = Periodo & {
  segmento: Segmento;
  fonte: string;
  revisao: string;
  versao: number | null;
  totais: Totais;
  dias: Dia[];
  cobertura?: { dias?: CoberturaDia[] };
};
type Indicador = "faturamento_centavos" | "pedidos";

const numeros = new Intl.NumberFormat("pt-BR");
const reais = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });
const abreviado = new Intl.NumberFormat("pt-BR", { notation: "compact", maximumFractionDigits: 1 });
const percentual = new Intl.NumberFormat("pt-BR", { style: "percent", maximumFractionDigits: 1 });
const dinheiro = (centavos: number) => reais.format(centavos / 100);
const dataBr = (data: string) => data.split("-").reverse().join("/");
const umDia = 86400000;
const emissaoFutura = "Há pedidos com data de emissão futura em Belém. Confira a origem antes de consolidar as vendas.";

function movimentoFuturo(dias: Dia[]) {
  const hoje = dataLocal(new Date());
  return dias.some(dia => dia.data > hoje && dia.pedidos > 0);
}

function dataValida(dia: string) {
  return typeof dia === "string" && /^\d{4}-\d{2}-\d{2}$/.test(dia) && !dia.startsWith("0000-") &&
    Number.isFinite(Date.parse(dia)) && new Date(dia).toISOString().startsWith(dia);
}

// A rota de referência continua restrita à Farma. O componente de apresentação
// recebe os dados já autorizados e normalizados do leitor de cada segmento.
export function lerVendas(data: Vendas, periodo: Periodo, segmento: Segmento = "FARMA") {
  const publicacao = segmento === "FARMA"
    ? data?.fonte === "data_studio_producao" && /^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i.test(data.revisao) &&
      data.versao !== null && Number.isSafeInteger(data.versao) && data.versao >= 1
    : data?.fonte === "postgresql_pet" && /^(?:incremental|noturno):[0-9]+$/.test(data.revisao) && data.versao === null;
  const valido = (row: Totais) =>
    Number.isSafeInteger(row?.pedidos) && row.pedidos >= 0 &&
    Number.isSafeInteger(row.produtos_centavos) && row.produtos_centavos >= 0 &&
    Number.isSafeInteger(row.frete_centavos) && row.frete_centavos >= 0 &&
    Number.isSafeInteger(row.faturamento_centavos) &&
    (row.pedidos > 0 || row.faturamento_centavos === 0) &&
    row.produtos_centavos + row.frete_centavos === row.faturamento_centavos;
  if (data?.segmento !== segmento || !publicacao || typeof data.revisao !== "string" ||
      data.inicio !== periodo.inicio || data.fim !== periodo.fim ||
      !dataValida(data.inicio) || !dataValida(data.fim) || data.fim < data.inicio ||
      Date.parse(data.fim) - Date.parse(data.inicio) >= 366 * umDia ||
      !valido(data.totais) || !Array.isArray(data.dias) || data.dias.length > 366 ||
      data.dias.some((dia, i) => !valido(dia) || !dataValida(dia.data) ||
        dia.data < data.inicio || dia.data > data.fim || (i > 0 && data.dias[i - 1].data >= dia.data))) {
    throw new Error("A fonte devolveu uma resposta incompatível.");
  }
  if (movimentoFuturo(data.dias)) throw new Error(emissaoFutura);
  const leituras = data.cobertura?.dias;
  if (leituras != null && (!Array.isArray(leituras) || leituras.length > 366 ||
      leituras.some(dia => !dia || !dataValida(dia.data) || dia.data < data.inicio || dia.data > data.fim ||
        typeof dia.situacao !== "string" ||
        [dia.pedidos_pendentes, dia.vinculos_pendentes].some(n => n != null && (!Number.isSafeInteger(n) || n < 0))) ||
      new Set(leituras.map(dia => dia.data)).size !== leituras.length)) {
    throw new Error("A cobertura dos dias é incompatível com a consulta.");
  }
  for (const campo of ["pedidos", "produtos_centavos", "frete_centavos", "faturamento_centavos"] as const) {
    const soma = data.dias.reduce((total, dia) => total + BigInt(dia[campo]), 0n);
    if (soma !== BigInt(data.totais[campo])) throw new Error("O total é incompatível com as vendas por dia.");
  }
  return data;
}

const feriadosFixos = new Set([
  "01-01", "04-21", "05-01", "08-15", "09-07", "10-12", "11-02", "11-15", "12-08", "12-25",
]);

// Calendário de Belém. A Sexta-feira Santa e Corpus Christi dependem da Páscoa.
function feriadosMoveis(ano: number) {
  const seculo = Math.floor(ano / 100);
  const resto = ano % 100;
  const ciclo = ano % 19;
  const ajuste = Math.floor((seculo - Math.floor((seculo + 8) / 25) + 1) / 3);
  const epacta = (19 * ciclo + seculo - Math.floor(seculo / 4) - ajuste + 15) % 30;
  const dias = (32 + 2 * (seculo % 4) + 2 * Math.floor(resto / 4) - epacta - resto % 4) % 7;
  const correcao = Math.floor((ciclo + 11 * epacta + 22 * dias) / 451);
  const base = epacta + dias - 7 * correcao + 114;
  const pascoa = Date.UTC(ano, Math.floor(base / 31) - 1, base % 31 + 1);
  return [pascoa - 2 * umDia, pascoa + 60 * umDia];
}

function eventoDia(data: string) {
  const date = new Date(data);
  const ano = date.getUTCFullYear();
  if (feriadosFixos.has(data.slice(5)) || (ano >= 2024 && data.endsWith("-11-20")) ||
      feriadosMoveis(ano).includes(date.getTime())) return "Feriado";
  return date.getUTCDay() === 0 ? "Domingo" : "";
}

function serie(report: Vendas, indicador: Indicador) {
  const dias = new Map(report.dias.map(dia => [dia.data, dia]));
  const leituras = report.cobertura?.dias;
  const cobertura = new Map(Array.isArray(leituras) ? leituras.map(dia => [dia.data, dia] as const) : []);
  const hoje = dataLocal(new Date());
  const pontos = [];
  for (let instante = Date.parse(report.inicio); instante <= Date.parse(report.fim); instante += umDia) {
    const date = new Date(instante);
    const data = date.toISOString().slice(0, 10);
    const dia = dias.get(data);
    const leitura = cobertura.get(data);
    const evento = eventoDia(data);
    const venda = !!dia && dia.pedidos > 0;
    const estado = estadoDia(data, hoje, venda, leitura);
    const valor = dia?.[indicador];
    const total = !venda || valor == null ? (estado.zero ? 0 : null) : indicador === "pedidos" ? valor : valor / 100;
    const cor = evento === "Feriado" ? "#da791d" : evento ? "#64748b" : estado.completo ? "#428495" : "#a9543b";
    pontos.push({ data, dia, total, evento, cor, ...estado });
  }
  return pontos;
}

type PontoDia = ReturnType<typeof serie>[number];

function IconeDia({ feriado }: { feriado: boolean }) {
  return <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="currentColor">
    {feriado ? <path d="M4 2h2v1c5-3 9 4 15 0v12c-6 4-10-3-15 0v7H4Z" /> :
      <path d="M21 14A9.8 9.8 0 0 1 10 3a9.3 9.3 0 1 0 11 11Z" />}
  </svg>;
}

function SeloDia({ ponto }: { ponto: PontoDia }) {
  const { evento, estado, aviso } = ponto;
  const estilo = evento === "Feriado" ? "feriado" : evento ? "domingo" :
    ponto.total !== null && ponto.completo ? "aberto" : "neutro";
  return <><span className={"nf-dia-selo " + estilo}>
    {evento && <IconeDia feriado={evento === "Feriado"} />}
    <span>{evento ? evento + " · " : ""}{estado}</span>
  </span>
    {aviso && <small className="nf-aviso">{aviso}</small>}
  </>;
}

function CalendarioVendas({ report }: { report: Vendas }) {
  const pontos = serie(report, "faturamento_centavos");
  const meses = Array.from(new Set(pontos.map(p => p.data.slice(0, 7))));
  const [selecionado, selecionar] = useState("");
  const mes = meses.includes(selecionado) ? selecionado : meses[0];
  const pos = meses.indexOf(mes);
  const linhas = useRef<HTMLDivElement>(null);
  useEffect(() => { if (linhas.current) linhas.current.scrollTop = 0; }, [mes, report]);
  if (!mes) return null;
  const primeiro = new Date(mes + "-01T00:00:00Z");
  const titulo = primeiro.toLocaleDateString("pt-BR", { month: "long", year: "numeric", timeZone: "UTC" });
  const dias = new Date(Date.UTC(primeiro.getUTCFullYear(), primeiro.getUTCMonth() + 1, 0)).getUTCDate();
  const porData = new Map(pontos.map(p => [p.data, p]));
  const semana = ["Dom", "Seg", "Ter", "Qua", "Qui", "Sex", "Sáb"];
  return <div className="nf-dias" aria-label="Calendário do Delivery" role="group">
    <section className="panel metricas-section nf-vendas">
      <h2>Vendas por dia</h2>
      <div className="nf-lista-dias" ref={linhas} tabIndex={0} role="region" aria-label={"Vendas de " + titulo}>
        <table>
          <thead><tr><th>Data</th><th>Delivery</th><th>Faturamento</th></tr></thead>
          <tbody>{pontos.map(p => <tr key={p.data} className={p.data.startsWith(mes) ? "" : "nf-outro-mes"}>
            <th scope="row"><time dateTime={p.data} title={dataBr(p.data)}>{dataBr(p.data).slice(0,5)}</time></th>
            <td><SeloDia ponto={p} /></td>
            <td>{p.total != null ? dinheiro(Math.round(p.total * 100)) : p.zero ? dinheiro(0) : "—"}</td>
          </tr>)}</tbody>
        </table>
      </div>
    </section>
    <section className="panel metricas-section nf-mes">
      <div className="nf-mes-topo">
        <button type="button" aria-label="Mês anterior" disabled={pos === 0} onClick={() => selecionar(meses[pos-1])}>‹</button>
        <h2 aria-live="polite">{titulo}</h2>
        <button type="button" aria-label="Próximo mês" disabled={pos === meses.length-1} onClick={() => selecionar(meses[pos+1])}>›</button>
      </div>
      <div className="nf-semana">{semana.map(dia => <strong key={dia}>{dia}</strong>)}</div>
      <div className="nf-grade">
        {Array.from({ length: dias }, (_, i) => {
          const chave = mes + "-" + String(i + 1).padStart(2, "0");
          const p = porData.get(chave);
          const evento = eventoDia(chave);
          const descricao = [dataBr(chave), evento, !p ? "Fora do período" :
            p.estado, p?.aviso].filter(Boolean).join(" · ");
          return <span key={chave} style={i === 0 ? { gridColumnStart: primeiro.getUTCDay()+1 } : undefined}
            className={(evento === "Feriado" ? "feriado" : evento ? "domingo" : "") + (p ? "" : " nf-fora")}
            aria-label={descricao} title={descricao}>{i+1}</span>;
        })}
      </div>
      <div className="nf-chave"><span className="domingo"><IconeDia feriado={false} /> Domingo</span>
        <span className="feriado"><IconeDia feriado /> Feriado</span></div>
    </section>
  </div>;
}

function CalendarioGrafico({ pontos }: { pontos: ReturnType<typeof serie> }) {
  const marcados = pontos.filter(ponto => ponto.total == null || ponto.evento || !ponto.completo);
  if (!marcados.length) return null;
  const grupos = new Map<string, { cor: string; datas: string[] }>();
  for (const { data, estado, aviso, evento, cor } of marcados) {
    const titulo = [evento, estado, aviso].filter(Boolean).join(" · ");
    if (!grupos.has(titulo)) grupos.set(titulo, { cor, datas: [] });
    grupos.get(titulo)?.datas.push(dataBr(data).slice(0, 5));
  }
  return <div aria-label="Datas do gráfico" role="group"
    style={{ display: "grid", gap: 6, paddingTop: 10, fontSize: 12, lineHeight: 1.45 }}>
    {Array.from(grupos, ([nome, { cor, datas }]) => (
      <div key={nome} style={{ display: "flex", gap: 8, alignItems: "baseline", flexWrap: "wrap" }}>
        <span style={{ borderLeft: "4px solid " + cor, paddingLeft: 7, fontWeight: 600 }}>{nome}</span>
        {datas.length <= 5 ? <span>{datas.join(", ")}</span> :
          <details><summary style={{ cursor: "pointer" }}>{datas.length} dias</summary>{datas.join(", ")}</details>}
      </div>
    ))}
  </div>;
}

// A geometria da curva, os eixos e o texto usam a mesma unidade. O papel
// nunca reutiliza as dimensões do telefone nem a densidade da tela.
function Curva({ pontos, indicador, compacto }: {
  pontos: PontoDia[]; indicador: Indicador; compacto: boolean;
}) {
  const largura = compacto ? 320 : 520, altura = compacto ? 190 : 202;
  const inicio = 66, fim = largura - 24, topo = 18, base = altura - 32;
  const valores = pontos.flatMap(p => p.total == null ? [] : [p.total]);
  const menor = Math.min(0, ...valores);
  const maior = Math.max(0, ...valores);
  const x = (i: number) => inicio + (fim - inicio) * i / (pontos.length - 1);
  const y = (n: number) => base - (base - topo) * (n - menor) / (maior - menor);
  const divisoes = indicador === "pedidos" ? Math.min(4, maior - menor) : 4;
  const marcas = Array.from({ length: divisoes + 1 }, (_, i) => {
    const v = menor + (maior - menor) * i / divisoes;
    return indicador === "pedidos" ? Math.round(v) : v;
  });
  const n = Math.min(pontos.length - 1, compacto ? 4 : 7);
  const datas = Array.from({ length: n + 1 }, (_, i) => Math.round((pontos.length - 1) * i / n));
  const curva = pontos.map(({ total }, i) => total == null ? "" :
    (pontos[i - 1]?.total == null ? "M" : "L") + x(i) + " " + y(total)).join(" ");
  return <svg className={compacto ? "nf-curva-compacta" : "nf-curva"}
      aria-hidden="true" viewBox={`0 0 ${largura} ${altura}`} preserveAspectRatio="xMidYMid meet">
    {marcas.map(v => <g key={v}>
      <line x1={inicio} x2={fim} y1={y(v)} y2={y(v)} stroke="var(--line)" />
      <text x={inicio - 8} y={y(v) + 4} textAnchor="end">{abreviado.format(v)}</text>
    </g>)}
    {datas.map(i => <text key={i} x={x(i)} y={base + 21} textAnchor="middle">
      {dataBr(pontos[i].data).slice(0, 5)}
    </text>)}
    <path d={curva} stroke="var(--accent)" strokeWidth="2.4" strokeLinejoin="round" fill="none" />
    {pontos.map(({ total, data }, i) => total == null ||
      (pontos.length > 34 && (pontos[i - 1]?.total != null || pontos[i + 1]?.total != null)) ? null :
      <circle key={data} cx={x(i)} cy={y(total)} r={3} fill="var(--accent)" />)}
  </svg>;
}

function GraficoVendas({ report, indicador }: { report: Vendas; indicador: Indicador }) {
  const pontos = serie(report, indicador);
  const observados = pontos.filter(p => p.total != null);
  if (!observados.length) return null;
  const primeiro = observados[0];
  const pedidos = indicador === "pedidos";
  const desenhar = observados.length > 1 && observados.some(p => p.total !== 0);
  return <>
    <div className="metricas-chart" role="img"
        aria-label={(pedidos ? "Pedidos válidos" : "Faturamento em reais") +
          " por dia. Os valores estão na tabela de vendas por dia."}>
      {desenhar ? <>
        <Curva pontos={pontos} indicador={indicador} compacto={false} />
        <Curva pontos={pontos} indicador={indicador} compacto />
      </> : <p className="nf-valor-dia">
        <span>{observados.length === 1 ? dataBr(primeiro.data) : "Nos dias conferidos"}</span>
        <strong>{pedidos ? numeros.format(primeiro.dia?.pedidos ?? 0) :
          dinheiro(primeiro.dia?.faturamento_centavos ?? 0)}</strong>
      </p>}
    </div>
    <CalendarioGrafico pontos={pontos} />
  </>;
}

export function Metricas() {
  const [filtros, setFiltros] = useState<Periodo>(() => {
    const hoje = dataLocal(new Date());
    return { inicio: hoje.slice(0, 7) + "-01", fim: hoje };
  });
  const [consulta, setConsulta] = useState<Periodo>(filtros);
  const [vendas, setVendas] = useState<Vendas>();
  const [busy, setBusy] = useState(true);
  const [erro, setErro] = useState("");
  const [filtroErro, setFiltroErro] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    const timer = setTimeout(() => controller.abort(), 58000);
    setBusy(true);
    setErro("");
    setVendas(undefined);
    fetch("/api/central/v1/metricas/vendas?" + new URLSearchParams(consulta), {
      credentials: "same-origin", cache: "no-store", redirect: "error", signal: controller.signal,
    }).then(async (response) => {
      if (response.status === 403) throw new Error("Sua conta ainda não tem acesso a Vendas da FarmaLíder.");
      if (response.status === 503 && (await response.json().catch(() => null))?.detail === "VENDAS_COM_EMISSAO_FUTURA") {
        throw new Error(emissaoFutura);
      }
      if (!response.ok) throw new Error("Não foi possível consultar a fonte de vendas. Tente novamente.");
      const report = lerVendas(await response.json(), consulta);
      if (active) setVendas(report);
    }).catch((reason) => {
      if (active) setErro(controller.signal.aborted ? "A fonte de vendas excedeu o prazo." :
        reason instanceof Error && !(reason instanceof TypeError)
          ? reason.message : "Não foi possível acessar a fonte de vendas.");
    }).finally(() => {
      clearTimeout(timer);
      if (active) setBusy(false);
    });
    return () => {
      active = false;
      clearTimeout(timer);
      controller.abort();
    };
  }, [consulta]);

  return <RelatorioVendas segmento="FARMA" ambiente="homologacao" vendas={vendas} busy={busy}>
      <form className="metricas-filter" onSubmit={(event) => {
        event.preventDefault();
        const intervalo = Date.parse(filtros.fim) - Date.parse(filtros.inicio);
        if (!dataValida(filtros.inicio) || !dataValida(filtros.fim) || intervalo < 0 || intervalo >= 366 * umDia) {
          setFiltroErro("Escolha um período de até 366 dias, com início anterior ou igual ao fim.");
          return;
        }
        setFiltroErro("");
        setVendas(undefined);
        setBusy(true);
        setConsulta({ ...filtros });
      }}>
        <CalendarDays size={18} aria-hidden="true" />
        <label>Início<input type="date" value={filtros.inicio} required
          onChange={(event) => setFiltros({ ...filtros, inicio: event.target.value })} /></label>
        <label>Fim<input type="date" value={filtros.fim} required
          onChange={(event) => setFiltros({ ...filtros, fim: event.target.value })} /></label>
        <button className="refresh" disabled={busy}>Aplicar período</button>
      </form>
      {filtroErro && <p role="alert">{filtroErro}</p>}
      {busy && <p className="waiting" role="status">Consultando a publicação de vendas…</p>}
      {erro && <div className="error-panel" role="alert"><div><h2>Vendas indisponíveis</h2><p>{erro}</p></div></div>}
  </RelatorioVendas>;
}

type Contexto = {
  segmento: Segmento;
  ambiente: "producao" | "homologacao";
  vendas?: Vendas;
  busy?: boolean;
  children?: ReactNode;
};

export function RelatorioVendas({ vendas, segmento, ambiente, busy, children }: Contexto) {
  const [indicador, setIndicador] = useState<Indicador>("faturamento_centavos");
  const [preparando, preparar] = useState(false);
  const marca = segmento === "FARMA" ? "FarmaLíder" : "Pets Líder";
  const origem = ambiente === "producao" ? "Produção" : "Homologação";
  const relatorio = useRef<HTMLDivElement>(null);
  const impressao = useRef(false);
  async function imprimir() {
    if (impressao.current || !vendas || busy) return;
    const alvo = relatorio.current;
    const revisao = alvo?.dataset.edicao;
    impressao.current = true;
    preparar(true);
    try {
      await document.fonts.ready;
      await new Promise<void>(resolve => requestAnimationFrame(() => resolve()));
      if (alvo?.isConnected && revisao && alvo.dataset.edicao === revisao) window.print();
    } finally {
      impressao.current = false;
      preparar(false);
    }
  }
  if (vendas && vendas.segmento !== segmento) return <p role="alert">Confira o segmento do relatório.</p>;
  if (vendas && movimentoFuturo(vendas.dias)) return <p role="alert">{emissaoFutura}</p>;
  const edicao = vendas && !busy
    ? [ambiente, segmento, vendas.inicio, vendas.fim, vendas.revisao, vendas.versao, indicador].join("|")
    : undefined;
  const totals = vendas?.totais;
  const pontos = vendas ? serie(vendas, "faturamento_centavos") : [];
  const semLeitura = !pontos.some(p => p.total != null || p.completo);
  const incompletos = pontos.filter(p => !p.completo).length;
  // Um zero confirmado em um dia não comprova ausência de pedidos no restante.
  const emAnalise = semLeitura || (totals?.pedidos === 0 && incompletos > 0);
  const kpis = totals && [
    { title: "Faturamento", value: dinheiro(totals.faturamento_centavos), icon: Banknote, primary: true },
    { title: "Pedidos válidos", value: numeros.format(totals.pedidos), icon: ShoppingBag },
    { title: "Receita de produtos", value: dinheiro(totals.produtos_centavos), icon: Package },
    { title: "Frete", value: dinheiro(totals.frete_centavos), icon: Truck },
  ];
  return (
    <div className="metricas" ref={relatorio} data-edicao={edicao}>
      <header className="metricas-heading">
        <div>
          <p className="metricas-kicker"><span className="metricas-print-name">NexoFlow Métricas</span><span>{marca}</span></p>
          <h1>Vendas</h1>
          <p>{origem} · Delivery</p>
        </div>
        <div className="metricas-export">
          <button className="metricas-secondary" disabled={!vendas || busy || preparando} onClick={imprimir}>
            <Printer size={16} aria-hidden="true" /> Imprimir
          </button>
          <button className="refresh" title="Abra a impressão e selecione Salvar como PDF" disabled={!vendas || busy || preparando}
            onClick={imprimir}>
            Exportar PDF <ArrowUpRight size={16} aria-hidden="true" />
          </button>
        </div>
      </header>
      {children}
      {vendas && totals && kpis && (
        <>
          <div className="metricas-source">
            <span>{dataBr(vendas.inicio)} a {dataBr(vendas.fim)} · Belém</span>
            <span title={vendas.revisao}>{vendas.versao == null ? "Revisão " + vendas.revisao : "Revisão publicada v" + vendas.versao}</span>
          </div>
          <section className="metricas-kpis" aria-label="Indicadores de vendas">
            {kpis.map(({ title, value, icon: Icon, primary }) => (
              <article key={title} className={primary ? "metrica-card metrica-primary" : "metrica-card"}>
                <span className="metrica-icon"><Icon size={17} aria-hidden="true" /></span>
                <h2>{title}</h2>
                <p>{emAnalise ? "Em análise" : value}</p>
              </article>
            ))}
          </section>
          {semLeitura ? (
            <p className="metricas-empty" role="status">Sem cobertura de vendas confirmada no período.</p>
          ) : incompletos ? (
            <p className="metricas-empty" role="status">Dados parciais · {incompletos === 1 ?
              "1 dia sem confirmação completa" : numeros.format(incompletos) + " dias sem confirmação completa"}.</p>
          ) : totals.pedidos === 0 && (
            <p className="metricas-empty" role="status">Sem vendas registradas na revisão para este período.</p>
          )}
          {!emAnalise && <div className="metricas-graphs">
              <section className="panel metricas-section" aria-labelledby="metricas-evolucao">
                <div className="metricas-graph-head">
                  <h2 id="metricas-evolucao">{pontos.length === 1 ? "Vendas do dia" : "Evolução diária"}</h2>
                  <div className="metricas-graph-controls" role="group" aria-label="Indicador do gráfico">
                    <button className="metricas-secondary" aria-pressed={indicador === "faturamento_centavos"}
                      onClick={() => setIndicador("faturamento_centavos")}>Faturamento</button>
                    <button className="metricas-secondary" aria-pressed={indicador === "pedidos"}
                      onClick={() => setIndicador("pedidos")}>Pedidos</button>
                  </div>
                </div>
                <p className="metricas-unit">
                  {indicador === "pedidos" ? "Pedidos válidos" : "Faturamento em reais"}
                  {pontos.some(p => p.total == null) &&
                    " · Dias sem registro ficam sem ponto no gráfico"}
                </p>
                <GraficoVendas report={vendas} indicador={indicador} />
              </section>
              <section className="panel metricas-section" aria-labelledby="metricas-composicao">
                <h2 id="metricas-composicao">Composição do faturamento</h2>
                <dl className="metricas-breakdown">
                  {[{ name: "Produtos", value: totals.produtos_centavos }, { name: "Frete", value: totals.frete_centavos }]
                    .map(({ name, value }) => {
                      const share = totals.faturamento_centavos > 0 && value >= 0 && value <= totals.faturamento_centavos
                        ? value / totals.faturamento_centavos : null;
                      return <div key={name}>
                        <dt>{name}</dt><dd>{dinheiro(value)}</dd>
                        {share !== null && <>
                          <progress aria-label={"Participação de " + name.toLowerCase()} value={share} max={1} />
                          <small>{percentual.format(share)} do faturamento</small>
                        </>}
                      </div>;
                    })}
                </dl>
              </section>
            </div>}
          <CalendarioVendas report={vendas} />
          {pontos.length > 0 && (
            <section className="panel metricas-section metricas-detail" aria-labelledby="metricas-dias">
              <h2 id="metricas-dias"><span className="nf-titulo-impresso">Vendas por dia</span><span className="nf-titulo-detalhe">Detalhamento financeiro diário</span></h2>
              <div className="metricas-table-wrap" tabIndex={0} role="region" aria-labelledby="metricas-dias">
                <table className="metricas-table">
                  <thead>
                      <tr className="nf-edicao-impressa"><th colSpan={5}>
                        <span>{marca} · {origem} · {dataBr(vendas.inicio)} a {dataBr(vendas.fim)}</span>
                        <span>Revisão {vendas.revisao}</span>
                      </th></tr>
                      <tr><th scope="col">Data</th><th scope="col">Pedidos</th><th scope="col">Produtos</th>
                    <th scope="col">Frete</th><th scope="col">Faturamento</th></tr></thead>
                  <tbody>{pontos.map(p => {
                    const valor = p.total != null ? p.dia : undefined;
                    const ausente = p.zero ? dinheiro(0) : "—";
                    return <tr key={p.data}><th scope="row">{dataBr(p.data)}
                      <span className="nf-estado-impresso">{[p.evento, p.estado, p.aviso].filter(Boolean).join(" · ")}</span>
                    </th><td>{valor ? numeros.format(valor.pedidos) : p.zero ? "0" : "—"}</td>
                      <td>{valor ? dinheiro(valor.produtos_centavos) : ausente}</td>
                      <td>{valor ? dinheiro(valor.frete_centavos) : ausente}</td>
                      <td>{valor ? dinheiro(valor.faturamento_centavos) : ausente}</td></tr>;
                  })}</tbody>
                </table>
              </div>
            </section>
          )}
          <p className="metricas-foot">Fonte PostgreSQL da VPS · {marca} · Revisão {vendas.revisao}</p>
        </>
      )}
    </div>
  );
}
