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
  const duracao = (Date.parse(fim) - Date.parse(inicio)) / 86400000 + 1;
  if (!Array.isArray(dias) || !dias.length || dias.length > duracao) return null;
  for (const d of dias) {
    if (!d || typeof d.data !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(d.data) ||
        !Number.isFinite(Date.parse(d.data)) || new Date(d.data).toISOString().slice(0,10) !== d.data ||
        d.data < inicio || d.data > fim || datas.has(d.data) ||
        typeof d.situacao !== "string" ||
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
