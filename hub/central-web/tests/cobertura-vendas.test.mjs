import test from "node:test";
import assert from "node:assert/strict";
import { estadoDia } from "../src/cobertura-vendas.ts";

const passado = "2026-11-15";
const hoje = "2026-11-17";
const dia = (funcionamento, situacao = "completo") => ({ data: passado, situacao, funcionamento });

test("domingo e feriado não substituem a escala do segmento nem a cobertura", () => {
  assert.equal(estadoDia(passado, hoje, false).estado, "Sem cobertura");
  assert.equal(estadoDia(passado, hoje, false, dia("programado")).estado, "Operação programada");
  assert.equal(estadoDia(passado, hoje, false, dia("fechado")).zero, false);
  assert.equal(estadoDia(passado, hoje, false, dia("aberto")).estado, "Aberto sem vendas");
  assert.equal(estadoDia(passado, hoje, false, dia("aberto")).zero, true);
  assert.equal(estadoDia(passado, hoje, false, dia(undefined)).estado, "Sem vendas");
});

test("o calendário não esconde venda ou pendência e não presume fechamento de hoje", () => {
  const conflito = estadoDia(passado, hoje, true, dia("fechado"));
  assert.equal(conflito.completo, false);
  assert.equal(conflito.estado, "Funcionamento em análise");
  for (const leitura of [dia("aberto", "parcial"), dia("fechado", "sem_cobertura"),
    {...dia("programado"), vinculos_pendentes: 1}, {...dia("aberto"), quantidade_desconhecida: true}]) {
    const p = estadoDia(passado, hoje, false, leitura);
    assert.equal(p.zero, false);
    assert.ok(p.aviso);
  }
  assert.equal(estadoDia(hoje, hoje, false, dia("aberto")).zero, false);
  assert.equal(estadoDia("2026-11-18", hoje, false, dia("programado")).aviso, "Data futura");
});
