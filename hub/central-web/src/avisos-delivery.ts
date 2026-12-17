import { conferirPeriodo, type Cobertura } from "./conciliacao";

type Segmento = "FARMA" | "PET";
type Relatorio = { totais?: {pedidos?:number; faturamento_centavos?:number}; inicio: string; fim: string; segmento: Segmento; revisao: string; cobertura?: Cobertura };
type ReactAPI = Pick<typeof import("react"), "useEffect" | "useState">;
type Consulta = (signal: AbortSignal) => Promise<Response>;
const datas = (lista: string[]) => lista.slice(0, 4).map(d => d.slice(8) + "/" + d.slice(5,7)).join(", ") +
  (lista.length > 4 ? " e mais " + (lista.length - 4) : "");

export function detalhes(c: Cobertura, segmento: Segmento, inicio: string, fim: string, totais?: Relatorio["totais"]) {
  const r = conferirPeriodo(c, inicio, fim);
  const numero = (n?: number) => n != null && Number.isSafeInteger(n) ? n.toLocaleString("pt-BR") : "Não informado";
  const valor = totais?.faturamento_centavos;
  const receita = valor != null && Number.isSafeInteger(valor) && (valor !== 0 || r?.completo)
    ? (valor / 100).toLocaleString("pt-BR", {style:"currency",currency:"BRL"}) : "Não informado";
  const pedidos = totais?.pedidos;
  const confirmado = r && !r.incompleto && !r.lacunas.length && segmento === "FARMA";
  return [
    ["Pedidos válidos", pedidos === 0 && !r?.completo ? "Não informado" : numero(pedidos)],
    ["Faturamento reconhecido", receita],
    ["Vínculos em conferência", r?.vinculos || confirmado ? numero(r?.vinculos) : "Não informado"],
    ["Valores em validação", r?.financeiros ? numero(r.financeiros) + (r.financeiros === 1 ? " pedido" : " pedidos") : confirmado ? "Nenhum pedido" : "Não informado"],
    ["Cobertura do período", !r || r.incompleto ? "Recibos incompletos" : r.completo ? "Completa" :
       r.lacunas.length ? "Parcial · " + datas(r.lacunas) : "Em conferência"],
    ["Repasses", "Não informado nesta consulta"],
  ];
}

export function mensagens(c: Cobertura, segmento: Segmento, inicio: string, fim: string) {
  const r = conferirPeriodo(c, inicio, fim);
  if (!r) return ["Cobertura indisponível para este período."];
  const linhas: string[] = [];
  if (r.financeiros) linhas.push((r.financeiros === 1 ? "1 pedido aguarda" : r.financeiros + " pedidos aguardam") +
    " validação do valor em " + datas(r.datasFinanceiras) + ". Esses valores ainda não entram no faturamento.");
  if (r.vinculos) linhas.push((r.vinculos === 1 ? "1 pedido já está incluído" : r.vinculos + " pedidos já estão incluídos") +
    " no faturamento. Comprador ou atendimento em conferência.");
  const faltam = r.dias.filter(d => d.situacao === "sem_cobertura").map(d => d.data);
  const leitura = r.lacunas.filter(d => !faltam.includes(d));
  if (r.incompleto) linhas.push("Os recibos disponíveis não confirmam a cobertura de todo o período.");
  if (leitura.length && !r.incompleto) {
    linhas.push("Leitura parcial em " + datas(leitura) + ". Os valores confirmados continuam no total.");
  }
  if (faltam.length && !r.incompleto) linhas.push("Sem cobertura confirmada em " + datas(faltam) + ".");
  if (segmento === "PET" && (r.incompleto || r.lacunas.length)) linhas.push("Repasses do Pets Líder · confirmação indisponível nesta consulta.");
  return linhas;
}

// Uma consulta somente de vendas para cada página ativa. Não recarregar a tabela
// de clientes nem trocar a revisão de um relatório paginado ou em impressão.
export function useAvisos(react: ReactAPI, rel: Relatorio | undefined, ambiente: string,
  pagina: string, pausado: boolean, consultar: Consulta, renovar: () => void) {
  type Estado = { ref: Relatorio; escopo: string; cobertura?: Cobertura; totais?: Relatorio["totais"]; aviso?: string };
  const [estado, definir] = react.useState<Estado>();
  const escopo = [ambiente, pagina, rel?.segmento, rel?.inicio, rel?.fim, rel?.revisao].join("|");
  react.useEffect(() => {
    if (!rel || pausado) return;
    const ref = rel;
    let fim = false, impressao = false, ocupado = false;
    let timer: number | undefined;
    const cancel = new AbortController();
    async function atualizar() {
      if (fim || document.hidden || impressao || ocupado) return;
      ocupado = true;
      window.clearTimeout(timer);
      try {
        const resposta = await consultar(AbortSignal.any([cancel.signal, AbortSignal.timeout(58000)]));
        if (fim) return;
        if ([401,403].includes(resposta.status)) { window.location.reload(); return; }
        if (!resposta.ok) throw Error();
        const r: Relatorio & { ambiente?: string; aba?: string } = await resposta.json();
        if (fim || impressao) return;
        if (r.segmento !== ref.segmento || r.inicio !== ref.inicio || r.fim !== ref.fim ||
            (r.segmento === "PET" && (r.ambiente !== ambiente || r.aba !== "vendas")) || !r.revisao) throw Error();
        if (!ref.revisao) throw Error();
        if (r.revisao !== ref.revisao) {
          definir({ref, escopo, aviso: "Há uma nova publicação. Atualize o período para conferir os valores."});
          if (Array.isArray(ref.cobertura?.dias) && ref.totais) renovar();
          return;
        }
        if (!conferirPeriodo(r.cobertura, ref.inicio, ref.fim) || !Array.isArray(r.cobertura?.janelas)) throw Error();
        definir({ref, escopo, cobertura: r.cobertura, totais: r.totais});
      } catch {
        if (!fim) definir(prev => ({ref, escopo, cobertura: prev?.ref === ref && prev.escopo === escopo ? prev.cobertura : undefined,
          aviso: "Não foi possível atualizar a cobertura. As pendências podem ter mudado."}));
      } finally {
        ocupado = false;
        if (!fim && !impressao && !document.hidden) timer = window.setTimeout(atualizar, 300000);
      }
    }
    function voltar() {
      window.clearTimeout(timer);
      if (!document.hidden) void atualizar();
    }
    function suspender() { impressao = true; window.clearTimeout(timer); }
    function retornar() { impressao = false; voltar(); }
    if (!Array.isArray(ref.cobertura?.dias) || !ref.totais) void atualizar();
    else timer = window.setTimeout(atualizar, 300000);
    document.addEventListener("visibilitychange", voltar);
    window.addEventListener("beforeprint", suspender);
    window.addEventListener("afterprint", retornar);
    return () => {
      fim = true;
      cancel.abort();
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", voltar);
      window.removeEventListener("beforeprint", suspender);
      window.removeEventListener("afterprint", retornar);
    };
  }, [rel, escopo, pausado]);
  const atual = rel && estado?.ref === rel && estado.escopo === escopo ? estado : undefined;
  return { totais: atual?.totais ?? rel?.totais, cobertura: atual?.cobertura ?? (Array.isArray(rel?.cobertura?.dias) ? rel.cobertura : undefined), aviso: atual?.aviso };
}
