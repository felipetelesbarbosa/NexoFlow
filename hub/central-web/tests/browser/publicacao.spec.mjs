import { test, expect } from "@playwright/test";

const primeira = "f3f4cbfd-eb3d-4c37-973c-b17190c3fe27";
const segunda = "c18195bf-9a62-42f1-ad55-5fdac45f99cf";
const venda = { pedidos: 1, produtos_centavos: 10000, frete_centavos: 500, faturamento_centavos: 10500 };

async function abrir(page, responder) {
  await page.clock.setFixedTime(new Date("2026-12-14T02:59:59Z"));
  await page.route("**/api/central/v1/sessao", route => route.fulfill({ json: {
    ambientes: ["homologacao"], papel: "convidado_metricas", hub_disponivel: false, metricas_farma: true,
  } }));
  await page.route("**/api/central/v1/metricas/**", route => {
    const { pathname, searchParams } = new URL(route.request().url());
    const inicio = searchParams.get("inicio"), fim = searchParams.get("fim");
    const dados = pathname.endsWith("/produtos") ? {
      produtos_com_codigo: 0, itens_sem_codigo: 0, itens_incompletos: 0,
      unidades: "0", receita_centavos: 0, ranking: [],
    } : { totais: venda, dias: [{ data: inicio, ...venda }] };
    return route.fulfill(responder({ ...dados, inicio, fim, segmento: "FARMA",
      fonte: "data_studio_producao", revisao: primeira, versao: 15 }, searchParams.get("revisao")));
  });
  await page.goto("/#metricas");
}

async function bloqueado(page, motivo) {
  await expect(page.getByRole("alert")).toContainText(motivo);
  await expect(page.getByRole("button", { name: "Exportar PDF" })).toBeDisabled();
  await expect(page.getByRole("button", { name: "Imprimir" })).toBeDisabled();
  await expect(page.locator(".metricas-kpis, .metricas-chart, .metricas-table, .metricas-foot")).toHaveCount(0);
}

test("Vendas rejeita UUID, dia civil e emissão futura inválidos antes da impressão", async ({ page }) => {
  let modo = "uuid";
  await abrir(page, dados => {
    if (modo === "uuid") dados.revisao = "-".repeat(36);
    if (modo === "dia") dados.dias[0].data = "2026-02-30";
    if (modo === "futuro") dados.dias[0].data = dados.fim;
    if (modo === "api") return { status: 503, json: { detail: "VENDAS_COM_EMISSAO_FUTURA" } };
    return { json: dados };
  });
  const aplicar = page.getByRole("button", { name: "Aplicar período" });
  await bloqueado(page, "incompatível");
  modo = "dia";
  await page.getByLabel("Início", { exact: true }).fill("2026-02-28");
  await page.getByLabel("Fim", { exact: true }).fill("2026-03-01");
  await aplicar.click();
  await bloqueado(page, "incompatível");
  modo = "parcial";
  await page.getByLabel("Início", { exact: true }).fill("2026-12-13");
  await page.getByLabel("Fim", { exact: true }).fill("2026-12-14");
  await aplicar.click();
  await expect(page.locator(".metricas-kpis")).toContainText("105,00");
  await expect(page.locator(".metricas-empty")).toContainText("Datas futuras");
  for (modo of ["api", "futuro"]) {
    await aplicar.click();
    await bloqueado(page, "emissão futura em Belém");
  }
  await page.clock.setFixedTime(new Date("2026-12-14T03:00:00Z"));
  await aplicar.click();
  await expect(page.locator(".metricas-table")).toContainText("14/12/2026");
});

test("Vendas e Produtos preservam a revisão até conflito ou mudança de período", async ({ page }) => {
  const consultas = [];
  let revisao = primeira, versao = 15, conflito = false;
  await abrir(page, (dados, esperada) => {
    consultas.push(esperada);
    if (conflito) return { status: 409 };
    return { json: { ...dados, revisao, versao } };
  });
  const aplicar = page.getByRole("button", { name: "Aplicar período" });
  const rodape = page.locator(".metricas-foot");
  await expect(rodape).toContainText(primeira);
  await page.getByRole("link", { name: "Produtos mais vendidos" }).click();
  await expect(page.getByRole("region", { name: "Indicadores de produtos" })).toBeVisible();
  await expect(rodape).toContainText(primeira);
  conflito = true;
  await page.getByRole("link", { name: "Vendas", exact: true }).click();
  await bloqueado(page, "revisão publicada mudou");
  conflito = false;
  revisao = segunda;
  versao = 16;
  await aplicar.click();
  await expect(rodape).toContainText(segunda);
  // Mesmo com HTTP 200, versão ou UUID divergentes invalidam a leitura.
  versao = 17;
  await page.getByRole("link", { name: "Produtos mais vendidos" }).click();
  await bloqueado(page, "revisão publicada mudou");
  await aplicar.click();
  await expect(rodape).toContainText(segunda);
  revisao = primeira;
  await page.getByRole("link", { name: "Vendas", exact: true }).click();
  await bloqueado(page, "revisão publicada mudou");
  await aplicar.click();
  await expect(rodape).toContainText(primeira);
  await page.getByLabel("Início", { exact: true }).fill("2026-11-30");
  await aplicar.click();
  await expect(page.locator(".metricas-source")).toContainText("30/11/2026");
  expect(consultas).toEqual([null, primeira, primeira, null, segunda, null, segunda, null, null]);
});

test("Vendas inclui zero comprovado sem linha e preserva lacunas na impressão", async ({ page }) => {
  const inicio = "2026-12-08", fim = "2026-12-09";
  let leitura = { funcionamento: "aberto" };
  await abrir(page, dados => {
    if (dados.inicio !== inicio) return { json: dados };
    return { json: { ...dados, dias: [{ data: fim, ...venda }], cobertura: { dias: [
      { data: fim, situacao: "completo" }, { data: inicio, situacao: "completo", ...leitura },
    ] } } };
  });
  const aplicar = page.getByRole("button", { name: "Aplicar período" });
  await page.getByLabel("Início", { exact: true }).fill(inicio);
  await page.getByLabel("Fim", { exact: true }).fill(fim);
  await aplicar.click();
  const linhas = page.locator(".metricas-table tbody tr");
  await expect(linhas).toHaveCount(2);
  await expect(page.locator(".metricas-unit")).not.toContainText("sem ponto");
  await page.emulateMedia({ media: "print" });
  await expect(linhas.first()).toContainText("08/12/2026");
  await expect(linhas.first().locator("td")).toHaveText(["0", /0,00/, /0,00/, /0,00/]);
  await expect(linhas.last()).toContainText("105,00");
  await page.emulateMedia({ media: "screen" });
  for (leitura of [{ funcionamento: "fechado" }, { pedidos_pendentes: 1 },
    { vinculos_pendentes: 1 }, { quantidade_desconhecida: true }, { situacao: "sem_cobertura" }]) {
    await aplicar.click();
    await expect(linhas).toHaveCount(1);
    await expect(linhas.first()).toContainText("09/12/2026");
    await expect(page.locator(".metricas-unit")).toContainText("sem ponto");
  }
});

test("Produtos com emissão futura desativa o ranking e a impressão", async ({ page }) => {
  await abrir(page, dados => dados.ranking && dados.fim === "2026-12-14"
    ? { status: 503, json: { detail: "VENDAS_COM_EMISSAO_FUTURA" } } : { json: dados });
  await page.getByRole("link", { name: "Produtos mais vendidos" }).click();
  await expect(page.getByRole("region", { name: "Indicadores de produtos" })).toBeVisible();
  await page.getByLabel("Fim", { exact: true }).fill("2026-12-14");
  await page.getByRole("button", { name: "Aplicar período" }).click();
  await bloqueado(page, "emissão futura em Belém");
});
