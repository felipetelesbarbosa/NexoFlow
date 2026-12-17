import { test } from "node:test";
import assert from "node:assert/strict";
import { avisosDia, resumoCobertura } from "../src/conciliacao.ts";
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
