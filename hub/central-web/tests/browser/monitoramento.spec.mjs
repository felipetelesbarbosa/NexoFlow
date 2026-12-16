import { expect, test } from "@playwright/test";

const endpoint = "**/api/central/v1/monitoramento?*";
const hml = {
  ambiente: "homologacao", atualizado: 1797445546,
  rotinas: [{
    id: "NfInfraHmlTest01", nome: "Infraestrutura", env: "hml", ativa: false, agenda: null,
    consulta_entregas: true,
    execucoes: [{ id: 42, hora: 1797438489, status: "success", modo: "cli", erros: null, envios: null, resultado: "hml_ok" }],
  }],
};
const prod = {
  ambiente: "producao", atualizado: 1797445486,
  rotinas: [{
    id: "NfApiEnvio081700", nome: "Resumo da API FarmaLíder", env: "prod", ativa: true, agenda: "0 0 8,17 * * *",
    consulta_entregas: true,
    execucoes: [{
      id: 60, hora: 1797438242, status: "success", modo: "trigger", erros: "0", envios: "2",
      entregas: [
        { destino: "Responsável", estado: "aceito", hora: 1797438242 },
        { destino: "TI", estado: "entregue", hora: 1797438337, tentativas_falhas: 2 },
        { destino: "privado@example.invalid", estado: "pendente" },
        { destino: "Outro", estado: "falha" },
      ],
    }],
  }],
};

function session(page, admin = true) {
  return page.route("**/api/central/v1/sessao", route => route.fulfill({
    json: {
      ambientes: ["homologacao", "producao"], gerencia_usuarios: admin,
      hub_disponivel: true, papel: admin ? "super_admin" : "admin",
    },
  }));
}

test("aba dedicada para Super Admin exibe os quatro estados e isola HML da produção", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await session(page);
  await page.route(endpoint, route => route.fulfill({
    json: new URL(route.request().url()).searchParams.get("ambiente") === "producao" ? prod : hml,
  }));
  await page.goto("/#monitoramento");
  await expect(page.getByRole("heading", { name: "Monitoramento", exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Infraestrutura", exact: true })).toBeVisible();
  await expect(page.getByText("Sem recibos de e-mail disponíveis neste ambiente.")).toBeVisible();
  const choose = page.getByRole("combobox", { name: "Ambiente da Central" });
  await choose.selectOption("producao");
  const latestRecipients = page.locator(".monitor-mail > .monitor-recipients");
  for (const label of ["E-Commerce", "TI"]) {
    await expect(latestRecipients.getByText(label, { exact: true })).toBeVisible();
  }
  await expect(page.getByText("Responsável", { exact: true })).toHaveCount(0);
  for (const status of ["Envio aceito", "Entrega confirmada", "Pendente", "Falha"]) {
    await expect(latestRecipients.getByText(status, { exact: true })).toBeVisible();
  }
  const legend = page.getByText("O provedor aceitou a solicitação de envio.");
  await expect(legend).toBeHidden();
  await page.getByText("Entenda os estados", { exact: true }).click();
  await expect(legend).toBeVisible();
  await expect(page.getByText("privado@example.invalid")).toHaveCount(0);
  await expect(latestRecipients.getByText("Tentativas anteriores com falha · 2", { exact: true })).toBeVisible();
  await page.getByText("Histórico e detalhes (1)", { exact: true }).click();
  const routine = page.getByRole("article");
  await routine.locator(".monitor-run summary").filter({ hasText: "Concluída" }).click();
  await expect(routine.getByRole("link", { name: "Abrir execução no n8n" })).toHaveAttribute(
    "href", "https://n8n.nexoflowhub.com.br/workflow/NfApiEnvio081700/executions/60",
  );
  const toggle = page.getByRole("button", { name: /Tema escuro|Tema grafite/i });
  await toggle.click();
  await expect(page.locator("html")).toHaveAttribute("data-tema", "grafite");
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await choose.selectOption("homologacao");
  await expect(page.getByText("Entrega confirmada", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Infraestrutura", exact: true })).toBeVisible();
});

test("acesso direto de perfil restrito não abre a aba nem consulta a API", async ({ page }) => {
  await session(page, false);
  let requests = 0;
  await page.route(endpoint, route => { requests++; return route.abort(); });
  await page.goto("/#monitoramento");
  await expect(page.getByText("Área exclusiva do Super Admin.", { exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: "Monitoramento", exact: true })).toHaveCount(0);
  expect(requests).toBe(0);
});

test("recusa resposta de ambiente diferente do selecionado", async ({ page }) => {
  await session(page);
  await page.route(endpoint, route => route.fulfill({ json: prod }));
  await page.goto("/#monitoramento");
  await expect(page.getByRole("alert")).toContainText("Monitoramento indisponível");
  await expect(page.getByText("Entrega confirmada", { exact: true })).toHaveCount(0);
});

test("organiza as rotinas em cartões responsivos e recolhe a ajuda de e-mail", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await session(page);
  const response = {
    ...hml,
    rotinas: [...hml.rotinas, {
      id: "NfApiMonitorHml1", nome: "Validação da API FarmaLíder", env: "hml", ativa: false,
      agenda: null, consulta_entregas: true, execucoes: [],
    }],
  };
  await page.route(endpoint, route => route.fulfill({ json: response }));
  await page.goto("/#monitoramento");
  const navigation = page.getByRole("navigation", { name: "Navegação principal" });
  const monitorLink = navigation.getByRole("link", { name: "Monitoramento", exact: true });
  await expect(monitorLink.locator("svg")).toHaveClass(/lucide-monitor-search/);
  const links = await navigation.getByRole("link").evaluateAll(items => items.map(item => item.getAttribute("href")));
  const monitorIndex = links.indexOf("#monitoramento");
  expect(links.slice(monitorIndex - 1, monitorIndex + 2)).toEqual(["#consumo", "#monitoramento", "#infraestrutura"]);

  const cards = page.getByRole("article");
  await expect(cards).toHaveCount(2);
  const layout = () => cards.evaluateAll(elements => elements.map(element => {
    const { top, left } = element.getBoundingClientRect();
    return { top, left, padding: parseFloat(getComputedStyle(element).paddingLeft) };
  }));
  const [first, second] = await layout();
  expect(first.top).toBe(second.top);
  expect(second.left).toBeGreaterThan(first.left);
  expect(first.padding).toBeGreaterThanOrEqual(16);

  await page.setViewportSize({ width: 375, height: 812 });
  const [above, below] = await layout();
  expect(above.left).toBe(below.left);
  expect(below.top).toBeGreaterThan(above.top);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  await expect(page.getByRole("region", { name: "Envios de e-mail" })).toContainText("Sem recibos");
});

test("atualiza os recibos a cada minuto e remove os dados se o acesso for revogado", async ({ page }) => {
  await session(page);
  await page.clock.install({ time: new Date((hml.atualizado + 181) * 1000) });
  let requests = 0;
  await page.route(endpoint, route => {
    requests++;
    return requests === 1 ? route.fulfill({ json: hml }) : route.fulfill({ status: 403 });
  });
  await page.goto("/#monitoramento");
  await expect(page.getByText(/Atualização atrasada/)).toBeVisible();
  await expect(page.getByRole("article")).toBeVisible();
  await page.clock.fastForward(60_000);
  await expect(page.getByRole("alert")).toContainText("Super Admin");
  await expect(page.getByRole("article")).toHaveCount(0);
});
