export type CoberturaDia = {
  data: string;
  situacao: string;
  pedidos_pendentes?: number;
  vinculos_pendentes?: number;
  quantidade_desconhecida?: boolean;
};

export function avisosDia(dia?: CoberturaDia) {
  if (!dia) return [];
  const avisos: string[] = [];
  if (dia.situacao === "sem_cobertura") avisos.push("Sem cobertura confirmada");
  if (dia.quantidade_desconhecida) avisos.push("Leitura incompleta · quantidade em aberto");
  if (dia.pedidos_pendentes) avisos.push("Valor em validação · fora do total");
  if (dia.vinculos_pendentes) avisos.push("Vínculo em conferência · venda já incluída");
  if (dia.situacao === "parcial" && !avisos.length) avisos.push("Cobertura parcial");
  return avisos;
}

export function resumoCobertura(dias: CoberturaDia[] | undefined, inicio: string, fim: string) {
  const datas = new Set<string>();
  const lacunas: string[] = [];
  let vinculos = 0;
  let financeiros = 0;
  let completos = 0;
  if (!dataValida(inicio) || !dataValida(fim) || fim < inicio) return null;
  const duracao = (Date.parse(fim) - Date.parse(inicio)) / 86400000 + 1;
  if (!Array.isArray(dias) || duracao > 366 || !dias.length || dias.length > duracao) return null;
  for (const d of dias) {
    if (!d || !dataValida(d.data) ||
        d.data < inicio || d.data > fim || datas.has(d.data) ||
        !["completo", "parcial", "em_conciliacao", "sem_cobertura", "futuro"].includes(d.situacao) ||
        (d.quantidade_desconhecida !== undefined && typeof d.quantidade_desconhecida !== "boolean") ||
        [d.pedidos_pendentes, d.vinculos_pendentes].some(n => n !== undefined && (!Number.isSafeInteger(n) || n < 0))) return null;
    datas.add(d.data);
    if (d.quantidade_desconhecida || d.situacao === "sem_cobertura" ||
        (d.situacao === "parcial" && !d.vinculos_pendentes && !d.pedidos_pendentes)) lacunas.push(d.data);
    if (d.situacao === "completo" && d.quantidade_desconhecida === false && d.pedidos_pendentes === 0 && d.vinculos_pendentes === 0) completos++;
    vinculos += d.vinculos_pendentes ?? 0;
    financeiros += d.pedidos_pendentes ?? 0;
    if (!Number.isSafeInteger(vinculos) || !Number.isSafeInteger(financeiros)) return null;
  }
  return { vinculos, financeiros, lacunas, incompleto: datas.size !== duracao, completo: completos === duracao };
}

export type Cobertura = {
  dias?: CoberturaDia[];
  janelas?: { inicio: string; fim: string; fonte: string }[];
  recibos_indisponiveis?: boolean;
  parcial?: boolean;
};

function dataValida(x: string) {
  return typeof x === "string" && /^\d{4}-\d{2}-\d{2}$/.test(x) &&
    Number.isFinite(Date.parse(x)) && new Date(x).toISOString().slice(0, 10) === x;
}

// As janelas da API já representam apenas a última decisão de cada fonte.
// Um mesmo dia pode estar aberto nas duas fontes. Nunca duplicar os pedidos.
export function conferirPeriodo(c: Cobertura | null | undefined, inicio: string, fim: string) {
  const resumo = resumoCobertura(c?.dias, inicio, fim);
  if (!resumo || !c?.dias) return null;
  const abertas = new Set<string>();
  const fontes = new Set<string>();
  let semRecibo = c.recibos_indisponiveis !== false || !Array.isArray(c.janelas);
  if (Array.isArray(c.janelas)) {
    for (const j of c.janelas) {
      if (!j || !dataValida(j.inicio) || !dataValida(j.fim) || j.inicio > j.fim ||
          !["Histórico READY", "Analytics"].includes(j.fonte)) {
        semRecibo = true;
        continue;
      }
      if (j.fim < inicio || j.inicio > fim) continue;
      fontes.add(j.fonte === "Histórico READY" ? "Histórico" : "Analytics");
      for (let t = Math.max(Date.parse(j.inicio), Date.parse(inicio));
           t <= Math.min(Date.parse(j.fim), Date.parse(fim)); t += 86400000) {
        abertas.add(new Date(t).toISOString().slice(0, 10));
      }
    }
  }
  const dias = c.dias.map(d => abertas.has(d.data) ? { ...d, quantidade_desconhecida: true } : d);
  const lacunas = [...new Set([...resumo.lacunas, ...abertas])].sort();
  const datasFinanceiras = dias.filter(d => d.pedidos_pendentes).map(d => d.data).sort();
  const incompleto = resumo.incompleto || semRecibo || dias.some(d =>
    d.pedidos_pendentes === undefined || d.vinculos_pendentes === undefined || d.quantidade_desconhecida === undefined);
  return { ...resumo, dias, lacunas, datasFinanceiras, fontes: [...fontes], incompleto,
    completo: resumo.completo && !incompleto && !lacunas.length && c.parcial !== true };
}
