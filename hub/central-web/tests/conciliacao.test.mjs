import { test } from "node:test";
import assert from "node:assert/strict";
import { avisosDia, conferirPeriodo, resumoCobertura } from "../src/conciliacao.ts";
const data = "2026-12-01";
const dia = { data, situacao: "completo", pedidos_pendentes: 0, vinculos_pendentes: 0, quantidade_desconhecida: false };
test("Vínculo isolado preserva a venda reconhecida", () => {
  const item = { ...dia, situacao: "parcial", vinculos_pendentes: 2 };
  assert.deepEqual(avisosDia(item), ["Vínculo em conferência · venda já incluída"]);
  assert.equal(resumoCobertura([item], data, data).financeiros, 0);
});
test("Cobertura ambígua não autoriza zero nem duplicação", () => {
  assert.equal(resumoCobertura([dia], data, data).completo, true);
  assert.equal(resumoCobertura([{ data, situacao: "completo" }], data, data).completo, false);
  for (const lista of [[], [dia,dia], [{ ...dia, pedidos_pendentes: -1 }], [{ ...dia, vinculos_pendentes: "1" }]]) {
    assert.equal(resumoCobertura(lista, data, "2026-12-02"), null);
  }
  assert.equal(resumoCobertura([dia], data, "2026-12-02").incompleto, true);
});

test("Cada fonte mantém sua própria janela até a baixa. O vínculo continua incluído", () => {
  const fim = "2026-12-02";
  const dias = [dia, { ...dia, data: fim, situacao: "parcial", vinculos_pendentes: 4 }];
  const historico = { inicio: "2026-11-30", fim, fonte: "Histórico READY" };
  const analytics = { inicio: fim, fim, fonte: "Analytics" };
  const ler = janelas => conferirPeriodo({ dias, janelas, recibos_indisponiveis: false }, data, fim);
  assert.deepEqual(ler([historico, analytics]).lacunas, [data, fim]);
  assert.deepEqual(ler([analytics]).lacunas, [fim]);
  assert.deepEqual(ler([historico]).lacunas, [data, fim]);
  assert.deepEqual(ler([]).lacunas, []);
  assert.equal(ler([]).financeiros, 0);
  assert.equal(ler([]).vinculos, 4);
  assert.equal(ler([analytics, analytics]).vinculos, 4);
  assert.deepEqual(ler([{ ...analytics, inicio: "2026-12-03", fim: "2026-12-05" }]).lacunas, []);
});

test("Dados incompletos, datas inválidas ou recibos ausentes não confirmam o fechamento", () => {
  const cobertura = { dias: [dia], janelas: [], recibos_indisponiveis: false };
  assert.equal(conferirPeriodo(cobertura, data, data).completo, true);
  for (const ajuste of [{ recibos_indisponiveis: true }, { janelas: undefined },
    { janelas: [{ inicio: "2026-02-30", fim: data, fonte: "Analytics" }] },
    { dias: [{...dia, quantidade_desconhecida: true}] }, { parcial: true }]) {
    assert.equal(conferirPeriodo({...cobertura, ...ajuste}, data, data).completo, false);
  }
});
