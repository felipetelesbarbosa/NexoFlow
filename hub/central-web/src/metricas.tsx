import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowUpRight, Banknote, CalendarDays, Package, Printer, ShoppingBag, Truck } from "lucide-react";
import { dataLocal } from "./resumo";
import { paginasMetricas, previas } from "./metricas-paginas";
import type { PaginaMetricas } from "./metricas-paginas";
import {
  Anuncios, PedidosAnuncios, PreviaMetricas, Produtos, conferirPublicacao, dataValida,
  fixarPublicacao, lerAnuncios, lerProdutos, periodoValido, procedencia, reiniciarLeitura,
} from "./metricas-relatorios";
import type { Periodo, Publicacao, Referencia, RelatorioAnuncios, RelatorioProdutos } from "./metricas-relatorios";
import "./metricas.css";

type Totais = {
  pedidos: number;
  produtos_centavos: number;
  frete_centavos: number;
  faturamento_centavos: number;
};
type Dia = Totais & { data: string };
type Vendas = Publicacao & {
  totais: Totais;
  dias: Dia[];
  cobertura?: { dias: { data: string; situacao: string; funcionamento?: "aberto" | "fechado" | "programado";
    pedidos_pendentes?: number; vinculos_pendentes?: number; quantidade_desconhecida?: boolean }[] };
};
type Indicador = "faturamento_centavos" | "pedidos";

const numeros = new Intl.NumberFormat("pt-BR");
const abreviado = new Intl.NumberFormat("pt-BR", { notation: "compact", maximumFractionDigits: 1 });
const percentual = new Intl.NumberFormat("pt-BR", { style: "percent", maximumFractionDigits: 1 });
// Os totais validados são inteiros seguros. Dividi-los em ponto flutuante
// antes da formatação pode alterar o último centavo.
function dinheiro(centavos: number) {
  const valor = BigInt(centavos);
  const fracao = String(valor % 100n).padStart(2, "0");
  return `R$\u00a0${numeros.format(valor / 100n)},${fracao}`;
}
const dataBr = (data: string) => data.split("-").reverse().join("/");
const umDia = 86400000;
const emissaoFutura = "Há pedidos com data de emissão futura em Belém. Confira a origem antes de consolidar as vendas.";

function intervalos(dias: string[]) {
  const grupos: { inicio: string; fim: string }[] = [];
  for (const dia of dias) {
    const anterior = grupos.at(-1);
    if (anterior && Date.parse(dia) - Date.parse(anterior.fim) === umDia) {
      anterior.fim = dia;
    } else {
      grupos.push({ inicio: dia, fim: dia });
    }
  }
  return grupos.map(({ inicio, fim }) => inicio === fim
    ? dataBr(inicio) : `${dataBr(inicio)} a ${dataBr(fim)}`).join(", ");
}

function lerVendas(data: Vendas, periodo: Periodo) {
  conferirPublicacao(data, periodo);
  const valido = (row: Totais) =>
    Number.isSafeInteger(row?.pedidos) && row.pedidos >= 0 &&
    Number.isSafeInteger(row.produtos_centavos) && row.produtos_centavos >= 0 &&
    Number.isSafeInteger(row.frete_centavos) && row.frete_centavos >= 0 &&
    (row.pedidos > 0 || row.faturamento_centavos === 0) &&
    Number.isSafeInteger(row.faturamento_centavos) &&
    row.produtos_centavos + row.frete_centavos === row.faturamento_centavos;
  if (!valido(data.totais) || !Array.isArray(data.dias) || data.dias.length > 366 ||
      data.dias.some((dia, i) => !valido(dia) || !dataValida(dia.data) ||
        dia.data < data.inicio || dia.data > data.fim || (i > 0 && data.dias[i - 1].data >= dia.data))) {
    throw new Error("A fonte devolveu uma resposta incompatível.");
  }
  for (const campo of ["pedidos", "produtos_centavos", "frete_centavos", "faturamento_centavos"] as const) {
    const soma = data.dias.reduce((total, dia) => total + BigInt(dia[campo]), 0n);
    if (soma !== BigInt(data.totais[campo])) throw new Error("O total diverge das vendas por dia.");
  }
  const leituras = data.cobertura?.dias ?? [];
  if (!Array.isArray(leituras) || leituras.length > 366 ||
      leituras.some(d => !d || !dataValida(d.data) || d.data < data.inicio || d.data > data.fim ||
        typeof d.situacao !== "string" ||
        (d.funcionamento != null && !["aberto", "fechado", "programado"].includes(d.funcionamento)) ||
        (d.quantidade_desconhecida != null && typeof d.quantidade_desconhecida !== "boolean") ||
        [d.pedidos_pendentes, d.vinculos_pendentes].some(n => n != null && (!Number.isSafeInteger(n) || n < 0))) ||
      new Set(leituras.map(d => d.data)).size !== leituras.length) {
    throw new Error("Não foi possível conferir a cobertura dos dias.");
  }
  const hoje = dataLocal(new Date());
  if (data.dias.some(d => d.pedidos > 0 && d.data > hoje)) throw new Error(emissaoFutura);
  // O zero diário depende da cobertura, mesmo quando a visão omite o dia.
  // Preservar as vendas parciais e não transformar um fechamento em venda zero.
  const porDia = new Map(data.dias.filter(d => d.pedidos > 0).map(d => [d.data, d]));
  let completos = 0;
  const fechados: string[] = [];
  const situacoes = new Map(leituras.map(d => [d.data, d.situacao]));
  const semCobertura: string[] = [];
  for (let cursor = Date.parse(data.inicio); cursor <= Date.parse(data.fim); cursor += umDia) {
    const dia = new Date(cursor).toISOString().slice(0, 10);
    const situacao = situacoes.get(dia);
    if (dia <= hoje && (!situacao || situacao === "sem_cobertura")) semCobertura.push(dia);
  }
  for (const d of leituras) {
    if (d.situacao !== "completo" || d.data >= hoje || d.pedidos_pendentes ||
        d.vinculos_pendentes || d.quantidade_desconhecida) continue;
    const venda = porDia.has(d.data);
    if (venda && d.funcionamento === "fechado") continue;
    completos++;
    if (d.funcionamento === "fechado") fechados.push(d.data);
    if (!venda && d.funcionamento !== "fechado") {
      porDia.set(d.data, { data: d.data, pedidos: 0, produtos_centavos: 0, frete_centavos: 0, faturamento_centavos: 0 });
    }
  }
  const dias = Array.from(porDia.values()).sort((a, b) => a.data.localeCompare(b.data));
  return { ...data, dias, semCobertura, fechados: fechados.sort(), futuro: data.fim > hoje,
    integral: completos === 1 + (Date.parse(data.fim) - Date.parse(data.inicio)) / umDia };
}

function serie(report: Vendas, indicador: Indicador) {
  const dias = new Map(report.dias.map((dia) => [dia.data, dia[indicador]]));
  const pontos = [];
  for (let instante = Date.parse(report.inicio); instante <= Date.parse(report.fim); instante += umDia) {
    const data = new Date(instante).toISOString().slice(0, 10);
    const total = dias.get(data);
    pontos.push({ data, total: total === undefined ? null : indicador === "pedidos" ? total : total / 100 });
  }
  return pontos;
}

function GraficoVendas({ report, indicador }: { report: Vendas; indicador: Indicador }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const node = canvas.current;
    const ctx = node?.getContext("2d");
    if (!node || !ctx) return;
    const pontos = serie(report, indicador);
    const grupos: { index: number; total: number }[][] = [];
    let anterior = -2;
    pontos.forEach(({ total }, index) => {
      if (total === null) return;
      if (index !== anterior + 1) grupos.push([]);
      grupos[grupos.length - 1].push({ index, total });
      anterior = index;
    });
    const valores = grupos.flatMap((grupo) => grupo.map(({ total }) => total));
    function draw() {
      if (!node || !ctx) return;
      const { width, height } = node.getBoundingClientRect();
      if (!width || !height) return;
      const scale = Math.min(window.devicePixelRatio || 1, 3);
      node.width = Math.round(width * scale);
      node.height = Math.round(height * scale);
      ctx.scale(scale, scale);
      const vars = getComputedStyle(node);
      const printing = window.matchMedia("print").matches;
      const ink = printing ? "#344253" : vars.getPropertyValue("--muted").trim();
      const grid = printing ? "#cbd4df" : vars.getPropertyValue("--chart-grid").trim();
      const accent = printing ? "#0051fa" : vars.getPropertyValue("--accent").trim();
      const left = 50, right = width - 15, top = 16, bottom = height - 30;
      const min = Math.min(0, ...valores);
      const max = Math.max(1, ...valores);
      const x = (index: number) => left + (right - left) *
        (pontos.length === 1 ? 0.5 : index / (pontos.length - 1));
      const y = (value: number) => bottom - (bottom - top) * (value - min) / (max - min);
      ctx.font = "11px Inter, sans-serif";
      ctx.fillStyle = ink;
      ctx.strokeStyle = grid;
      ctx.textAlign = "right";
      for (let i = 0; i <= 4; i++) {
        const total = min + (max - min) * i / 4;
        const pos = y(total);
        ctx.beginPath();
        ctx.moveTo(left, pos);
        ctx.lineTo(right, pos);
        ctx.stroke();
        if (indicador !== "pedidos" || max - min >= 4 || Number.isInteger(total)) {
          ctx.fillText(abreviado.format(total), left - 8, pos + 4);
        }
      }
      const markers = [...new Set([0, Math.floor((pontos.length - 1) / 2), pontos.length - 1])];
      markers.forEach((index, i) => {
        if (pontos.length > 1 && width < 350 && i !== 0 && i !== markers.length - 1) return;
        ctx.textAlign = pontos.length === 1 ? "center" : i === 0 ? "left" : i === markers.length - 1 ? "right" : "center";
        ctx.fillText(dataBr(pontos[index].data).slice(0, 5), x(index), height - 9);
      });
      for (const grupo of grupos) {
        ctx.fillStyle = accent;
        if (grupo.length === 1) {
          const [{ index, total }] = grupo;
          ctx.beginPath();
          ctx.arc(x(index), y(total), 3.5, 0, 2 * Math.PI);
          ctx.fill();
          continue;
        }
        ctx.beginPath();
        for (const [position, { index, total }] of grupo.entries()) {
          if (position === 0) ctx.moveTo(x(index), y(total));
          else ctx.lineTo(x(index), y(total));
        }
        ctx.strokeStyle = accent;
        ctx.lineWidth = 2.2;
        ctx.lineJoin = "round";
        ctx.stroke();
        ctx.lineTo(x(grupo[grupo.length - 1].index), y(0));
        ctx.lineTo(x(grupo[0].index), y(0));
        ctx.closePath();
        ctx.globalAlpha = 0.10;
        ctx.fill();
        ctx.globalAlpha = 1;
      }
    }
    const resize = new ResizeObserver(draw);
    resize.observe(node);
    const theme = new MutationObserver(draw);
    theme.observe(document.documentElement, { attributes: true, attributeFilter: ["data-tema"] });
    window.addEventListener("beforeprint", draw);
    window.addEventListener("afterprint", draw);
    draw();
    return () => {
      resize.disconnect();
      theme.disconnect();
      window.removeEventListener("beforeprint", draw);
      window.removeEventListener("afterprint", draw);
    };
  }, [report, indicador]);

  return (
    <canvas ref={canvas} className="metricas-chart" role="img"
      aria-label={indicador === "pedidos"
        ? "Pedidos válidos por dia. Os valores estão na tabela de vendas por dia."
        : "Faturamento em reais por dia. Os valores estão na tabela de vendas por dia."} />
  );
}

export function Metricas({ pagina }: { pagina: PaginaMetricas }) {
  const [filtros, setFiltros] = useState<Periodo>(() => {
    const hoje = dataLocal(new Date());
    return { inicio: hoje.slice(0, 7) + "-01", fim: hoje };
  });
  const [consulta, setConsulta] = useState<Periodo>(filtros);
  const [carregado, setCarregado] = useState<
    { destino: "vendas"; dados: ReturnType<typeof lerVendas> } |
    { destino: "produtos"; dados: RelatorioProdutos } |
    { destino: "anuncios"; dados: RelatorioAnuncios }
  >();
  const destino = pagina === "resumo" || pagina === "vendas" ? "vendas"
    : pagina === "produtos" || pagina === "anuncios" ? pagina : null;
  const atual = carregado?.destino === destino &&
    carregado.dados.inicio === consulta.inicio && carregado.dados.fim === consulta.fim ? carregado : undefined;
  const vendas = atual?.destino === "vendas" ? atual.dados : undefined;
  // Esta montagem atende somente FARMA em homologação. A primeira resposta
  // válida fixa a publicação para todas as abas do período, inclusive buscas.
  const referencia = useMemo<Referencia>(() => ({ current: null }), [consulta.inicio, consulta.fim]);
  const [indicador, setIndicador] = useState<Indicador>("faturamento_centavos");
  const [busy, setBusy] = useState(true);
  const [falha, setFalha] = useState<{ destino: string; periodo: Periodo; texto: string }>();
  const [filtroErro, setFiltroErro] = useState("");
  useEffect(() => {
    setCarregado(undefined);
    setFalha(undefined);
    if (destino === null) return;
    const controller = new AbortController();
    let active = true;
    const timer = setTimeout(() => controller.abort(), 58000);
    setBusy(true);
    const query = new URLSearchParams(consulta);
    if (referencia.current) query.set("revisao", referencia.current.revisao);
    fetch("/api/central/v1/metricas/" + destino + "?" + query, {
      credentials: "same-origin", cache: "no-store", redirect: "error", signal: controller.signal,
    }).then(async (response) => {
      if (!active) return;
      if (response.status === 403) throw new Error("Sua conta não tem acesso a este relatório FARMA.");
      if (response.status === 409) reiniciarLeitura(referencia);
      if (response.status === 503 && (await response.json().catch(() => null))?.detail === "VENDAS_COM_EMISSAO_FUTURA") {
        throw new Error(emissaoFutura);
      }
      if (!response.ok) throw new Error("Não foi possível consultar a fonte na VPS. Tente novamente.");
      const report = await response.json();
      if (!active) return;
      if (destino !== "vendas") conferirPublicacao(report, consulta);
      const relatorio = destino === "produtos" ? { destino, dados: lerProdutos(report) } as const
        : destino === "anuncios" ? { destino, dados: lerAnuncios(report) } as const
        : { destino, dados: lerVendas(report, consulta) } as const;
      fixarPublicacao(referencia, relatorio.dados);
      setCarregado(relatorio);
    }).catch((reason) => {
      if (active) setFalha({ destino, periodo: consulta,
        texto: controller.signal.aborted ? "A consulta à VPS excedeu o prazo." :
          reason instanceof Error && !(reason instanceof TypeError) ? reason.message : "Não foi possível consultar a VPS.",
      });
    }).finally(() => {
      clearTimeout(timer);
      if (active) setBusy(false);
    });
    return () => {
      active = false;
      clearTimeout(timer);
      controller.abort();
    };
  }, [consulta, destino, referencia]);
  const erro = falha?.destino === destino && falha.periodo === consulta ? falha.texto : "";
  const previa = Object.hasOwn(previas, pagina) ? pagina as keyof typeof previas : null;
  const carregando = destino !== null && (busy || (!atual && !erro));

  const totals = vendas?.totais;
  const emAnalise = !vendas?.integral && !totals?.pedidos;
  const kpis = totals && [
    { title: "Faturamento", value: dinheiro(totals.faturamento_centavos), icon: Banknote, primary: true },
    { title: "Pedidos válidos", value: numeros.format(totals.pedidos), icon: ShoppingBag },
    { title: "Receita de produtos", value: dinheiro(totals.produtos_centavos), icon: Package },
    ...(pagina === "resumo" ? [
      { title: "Ticket médio", value: totals.pedidos ? dinheiro(Math.round(totals.faturamento_centavos / totals.pedidos)) : "Sem pedidos", icon: Truck },
    ] : [{ title: "Frete", value: dinheiro(totals.frete_centavos), icon: Truck }]),
  ];
  return (
    <div className="metricas">
      <header className="metricas-heading">
        <div>
          <p className="metricas-kicker"><span className="metricas-print-name">NexoFlow Métricas</span><span>FARMA</span></p>
          <h1>{paginasMetricas[pagina]}</h1>
          <p>{previa ? previas[previa].escopo : procedencia(atual?.dados)}</p>
        </div>
        {destino && <div className="metricas-export">
          <button className="metricas-secondary" disabled={!atual || carregando} onClick={() => window.print()}>
            <Printer size={16} aria-hidden="true" /> Imprimir
          </button>
          <button className="refresh" title="Abra a impressão e selecione Salvar como PDF" disabled={!atual || carregando}
            onClick={() => window.print()}>
            Exportar PDF <ArrowUpRight size={16} aria-hidden="true" />
          </button>
        </div>}
      </header>
      {pagina !== "base" && <form className="metricas-filter" onSubmit={(event) => {
        event.preventDefault();
        if (!periodoValido(filtros)) {
          setFiltroErro("Escolha um período de até 366 dias, com início anterior ou igual ao fim.");
          return;
        }
        setFiltroErro("");
        setCarregado(undefined);
        setConsulta({ ...filtros });
      }}>
        <CalendarDays size={18} aria-hidden="true" />
        <label>Início<input type="date" value={filtros.inicio} required
          onChange={(event) => setFiltros({ ...filtros, inicio: event.target.value })} /></label>
        <label>Fim<input type="date" value={filtros.fim} required
          onChange={(event) => setFiltros({ ...filtros, fim: event.target.value })} /></label>
        <button className="refresh" disabled={carregando}>Aplicar período</button>
      </form>}
      {filtroErro && <p role="alert">{filtroErro}</p>}
      {carregando && <p className="waiting" role="status">Consultando a publicação na VPS…</p>}
      {erro && <div className="error-panel" role="alert"><div><h2>Falha ao carregar o relatório</h2><p>{erro}</p></div></div>}
      {atual && <div className="metricas-source">
        <span>{dataBr(atual.dados.inicio)} a {dataBr(atual.dados.fim)} · {atual.destino === "anuncios" ? "Fuso da conta Meta" : "Belém"}</span>
        <span title={atual.dados.revisao}>Revisão publicada v{atual.dados.versao}</span>
      </div>}
      {previa && <PreviaMetricas key={previa} pagina={previa} periodo={pagina === "base" ? undefined :
        dataBr(consulta.inicio) + " a " + dataBr(consulta.fim)} />}
      {pagina === "pedidos-dos-anuncios" && <PedidosAnuncios periodo={consulta} referencia={referencia} />}
      {atual?.destino === "produtos" && <Produtos relatorio={atual.dados} />}
      {atual?.destino === "anuncios" && <Anuncios relatorio={atual.dados} />}
      {vendas && totals && kpis && (
        <>
          <section className="metricas-kpis" aria-label="Indicadores de vendas">
            {kpis.map(({ title, value, icon: Icon, primary }) => (
              <article key={title} className={primary ? "metrica-card metrica-primary" : "metrica-card"}>
                <span className="metrica-icon"><Icon size={17} aria-hidden="true" /></span>
                <h2>{title}</h2>
                <p>{emAnalise ? "Em análise" : value}</p>
              </article>
            ))}
          </section>
          {!vendas.integral ? (
            <p className="metricas-empty" role="status">{emAnalise
              ? "Sem cobertura de vendas confirmada no período."
              : "Dados parciais. Estes valores incluem as vendas já identificadas no período."}
              {vendas.futuro && " Datas futuras estão sem cobertura."}</p>
          ) : totals.pedidos === 0 && (
            <p className="metricas-empty" role="status">Sem vendas registradas na revisão para este período.</p>
          )}
          {!emAnalise && vendas.dias.length > 0 && (
            <div className="metricas-graphs">
              <section className="panel metricas-section" aria-labelledby="metricas-evolucao">
                <div className="metricas-graph-head">
                  <h2 id="metricas-evolucao">Evolução diária</h2>
                  <div className="metricas-graph-controls" role="group" aria-label="Indicador do gráfico">
                    <button className="metricas-secondary" aria-pressed={indicador === "faturamento_centavos"}
                      onClick={() => setIndicador("faturamento_centavos")}>Faturamento</button>
                    <button className="metricas-secondary" aria-pressed={indicador === "pedidos"}
                      onClick={() => setIndicador("pedidos")}>Pedidos</button>
                  </div>
                </div>
                <p className="metricas-unit">
                  {indicador === "pedidos" ? "Pedidos válidos" : "Faturamento em reais"}
                  {vendas.dias.length < 1 + (Date.parse(vendas.fim) - Date.parse(vendas.inicio)) / umDia
                    && " · Dias sem registro ficam sem ponto"}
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
            </div>
          )}
          {pagina === "vendas" && vendas.dias.length > 0 && (
            <section className="panel metricas-section metricas-detail" aria-labelledby="metricas-dias">
              <h2 id="metricas-dias">Vendas por dia</h2>
              <div className="metricas-table-wrap" tabIndex={0} role="region" aria-labelledby="metricas-dias">
                <table className={vendas.dias.some(dia => dia.faturamento_centavos >= 10_000_000_000_000)
                  ? "metricas-table vendas-extensas" : "metricas-table"}>
                  <thead><tr><th scope="col">Data</th><th scope="col">Pedidos</th><th scope="col">Produtos</th>
                    <th scope="col">Frete</th><th scope="col">Faturamento</th></tr></thead>
                  <tbody>{vendas.dias.map((dia) => (
                    <tr key={dia.data}><th scope="row">{dataBr(dia.data)}</th><td>{numeros.format(dia.pedidos)}</td>
                      <td>{dinheiro(dia.produtos_centavos)}</td><td>{dinheiro(dia.frete_centavos)}</td>
                      <td>{dinheiro(dia.faturamento_centavos)}</td></tr>
                  ))}</tbody>
                </table>
              </div>
            </section>
          )}
          {pagina === "vendas" && (vendas.semCobertura.length > 0 || vendas.fechados.length > 0) && (
            <section className="panel metricas-section" aria-label="Cobertura por dia">
              <h2>Cobertura por dia</h2>
              {vendas.semCobertura.length > 0 && <p><strong>Sem cobertura</strong> · {intervalos(vendas.semCobertura)}</p>}
              {vendas.fechados.length > 0 && <p><strong>Delivery fechado</strong> · {intervalos(vendas.fechados)}</p>}
            </section>
          )}

        </>
      )}
      {atual && <p className="metricas-foot">{procedencia(atual.dados)} · FarmaLíder · Revisão {atual.dados.revisao}</p>}
    </div>
  );
}
