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
  for (const status of ["Envio aceito", "Entrega confirmada", "Pendente", "Falha"]) {
    await expect(page.getByText(status, { exact: true }).first()).toBeVisible();
  }
  await expect(page.getByText("privado@example.invalid")).toHaveCount(0);
  await expect(page.getByText("Tentativas anteriores com falha · 2", { exact: true }).first()).toBeVisible();
  await page.getByText("Detalhes técnicos e histórico (1)", { exact: true }).click();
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
