export type CoberturaDia = {
  data: string;
  situacao: string;
  funcionamento?: "aberto" | "fechado" | "programado";
  pedidos_pendentes?: number;
  vinculos_pendentes?: number;
  quantidade_desconhecida?: boolean;
};

// Domingo e feriado são marcações do calendário. Só a operação pode informar
// se o Delivery funcionou. A leitura financeira tem uma confirmação independente.
export function estadoDia(data: string, hoje: string, venda: boolean, leitura?: CoberturaDia) {
  const funcionamento = leitura?.funcionamento;
  const pendencia = leitura?.pedidos_pendentes ? "Pedidos em conferência" :
    leitura?.vinculos_pendentes ? "Vínculos em conferência" :
    leitura?.quantidade_desconhecida ? "Leitura pendente" : "";
  const completo = leitura?.situacao === "completo" && !pendencia;
  const parcial = leitura?.situacao === "parcial" || !!pendencia;
  const conflito = funcionamento === "fechado" && venda;
  let situacao = "";
  if (data > hoje) situacao = "Data futura";
  else if (parcial) situacao = "Conciliação parcial";
  else if (!completo) situacao = leitura?.situacao === "sem_cobertura" || !venda ?
    "Sem cobertura" : "Cobertura em análise";
  else if (data === hoje) situacao = "Dia em andamento";

  let estado = funcionamento === "programado" ? "Operação programada" :
    funcionamento === "fechado" ? "Fechado" : funcionamento === "aberto" ? "Aberto" : "";
  if (!venda && leitura?.situacao === "sem_cobertura" && funcionamento === "fechado") {
    estado = "Expediente não confirmado";
  } else if (conflito) estado = "Funcionamento em análise";
  else if (venda && !estado) estado = "Com vendas";
  else if (!venda && !situacao && funcionamento === "aberto") estado = "Aberto sem vendas";
  else if (!venda && !situacao && !estado) estado = "Sem vendas";

  const aviso = [estado && situacao, pendencia].filter(Boolean).join(" · ");
  return {
    estado: estado || situacao,
    aviso,
    completo: completo && !conflito && data < hoje,
    zero: completo && !venda && data < hoje && funcionamento !== "fechado",
  };
}
