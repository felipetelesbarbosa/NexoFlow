import { test, expect } from "@playwright/test";

const zero = { pedidos: 0, produtos_centavos: 0, frete_centavos: 0, faturamento_centavos: 0 };
const venda = { pedidos: 1, produtos_centavos: 10000, frete_centavos: 500, faturamento_centavos: 10500 };

async function abrir(page, dados) {
  await page.route("**/api/central/v1/sessao", route => route.fulfill({
    json: { ambientes: ["homologacao"], papel: "convidado_metricas", hub_disponivel: false, metricas_farma: true }
  }));
  await page.route("**/api/central/v1/metricas/vendas?*", route => {
    const params = new URL(route.request().url()).searchParams;
    return route.fulfill({ json: {
      inicio: params.get("inicio"), fim: params.get("fim"), segmento: "FARMA",
      fonte: "data_studio_producao", versao: 42, revisao: "f3f4cbfd-eb3d-4c37-973c-b17190c3fe27",
      totais: zero, dias: [], ...dados
    }});
  });
  await page.goto("/#metricas");
  await page.getByLabel("Início", { exact: true }).fill("2025-11-01");
  await page.getByLabel("Fim", { exact: true }).fill("2025-11-09");
  await page.getByRole("button", { name: "Aplicar período" }).click();
  await expect(page.locator(".metricas-filter button")).toBeEnabled();
}

test("cobertura independente do domingo e do feriado na tela e na impressão", async ({ page }) => {
  await abrir(page, {
    totais: venda,
    dias: [{ data: "2025-11-05", ...venda }],
    cobertura: { dias: [
      { data: "2025-11-01", situacao: "completo", funcionamento: "fechado" },
      { data: "2025-11-02", situacao: "completo", funcionamento: "programado" },
      { data: "2025-11-03", situacao: "completo", funcionamento: "aberto" },
      { data: "2025-11-04", situacao: "sem_cobertura" },
      { data: "2025-11-05", situacao: "parcial", pedidos_pendentes: 1 },
      { data: "2025-11-09", situacao: "parcial" },
    ] },
  });
  await expect(page.getByText("Revisão publicada v42")).toBeVisible();
  for (const media of ["screen", "print"]) {
    await page.emulateMedia({ media });
    const rows = page.locator(media === "screen" ? ".nf-lista-dias tbody tr" : ".metricas-table tbody tr");
    await expect(rows).toHaveCount(9, {timeout: 2000});
    await expect(rows.nth(0)).toContainText("Fechado");
    await expect(rows.nth(1)).toContainText("Feriado · Operação programada");
    await expect(rows.nth(2)).toContainText("Aberto sem vendas");
    await expect(rows.nth(2)).toContainText("0,00");
    await expect(rows.nth(3)).toContainText("Sem cobertura");
    await expect(rows.nth(3)).not.toContainText("0,00");
    await expect(rows.nth(4)).toContainText("105,00");
    await expect(rows.nth(4)).toContainText("Conciliação parcial");
    await expect(rows.nth(8)).toContainText("Domingo · Conciliação parcial");
    await expect(rows.nth(8)).not.toContainText("Fechado");
  }
  await expect(page.locator(".nf-dias")).toBeHidden();
  expect((await page.pdf({ preferCSSPageSize: true })).toString("ascii", 0, 5)).toBe("%PDF-");
});

test("sem evidência de leitura, calendário e cartões não simulam zero ou fechamento", async ({ page }) => {
  await abrir(page, {});
  await expect(page.locator(".nf-lista-dias")).not.toContainText("Fechado");
  await expect(page.locator(".metricas-kpis")).not.toContainText("0,00");
  await expect(page.locator(".metricas-empty")).toContainText("Sem cobertura");
});

test("rejeita um resumo da revisão com dias que não fecham nos centavos", async ({ page }) => {
  await abrir(page, { totais: venda, dias: [{ data: "2025-11-01", ...zero }] });
  await expect(page.getByRole("alert")).toContainText("incompatível");
  await expect(page.locator(".metricas-kpis")).toHaveCount(0);
});
