import { execFileSync } from "node:child_process";
import { devices, expect, test } from "@playwright/test";

test.use({ ...devices["Pixel 7"] });

for (const tema of ["claro", "grafite"]) {
  test(`Base de clientes mantém a receita histórica inteira no PDF ${tema}`, async ({ page }) => {
    const valores = ["R$ 217.568,41", "R$ 123.456.789,01"];
    const registros = Array.from({ length: 70 }, (_, i) => `Registro-${String(i + 1).padStart(2, "0")}`);
    await page.goto("/");
    await page.evaluate(({ tema, registros, valores }) => {
      document.documentElement.dataset.tema = tema;
      document.body.innerHTML = `<div class="metricas-page"><main><div class="metricas">
        <h1>Base de clientes</h1>
        <section class="metricas-section metricas-detail">
        <div class="metricas-table-wrap" role="region" aria-label="Base de clientes" style="max-width: 540px">
          <table class="metricas-table metricas-report-table">
            <thead><tr><th>Cliente</th><th>Contatos</th><th>Situação</th><th>Pedidos</th>
              <th>Receita histórica</th><th>Última compra</th></tr></thead>
            <tbody>${registros.map((id, i) => `<tr><th scope="row">${id}</th>
              <td>1</td><td>Com compra</td><td>1</td><td>${valores[i % 2]}</td><td>14/12/2026</td>
              </tr>`).join("")}</tbody>
          </table>
        </div>
        </section>
      </div></main></div>`;
    }, { tema, registros, valores });
    await page.evaluate(() => document.fonts.ready);

    const tabela = page.getByRole("table");
    const celulas = tabela.getByRole("row").nth(1).getByRole("cell");
    const larguraEmTela = await celulas.nth(3).evaluate(td => td.offsetWidth);
    await page.emulateMedia({ media: "print" });
    await expect(celulas.nth(2)).toHaveCSS("white-space", "normal");
    await expect(celulas.nth(3)).toHaveCSS("white-space", "nowrap");
    expect(await tabela.evaluate(table => Array.from(table.tBodies[0].rows).every(row => {
      const receita = row.cells[4];
      const texto = document.createRange();
      texto.selectNodeContents(receita);
      const caixa = texto.getBoundingClientRect();
      const celula = receita.getBoundingClientRect();
      return caixa.left >= celula.left && caixa.right <= celula.right && texto.getClientRects().length === 1;
    }))).toBe(true);
    const pdf = await page.pdf({ preferCSSPageSize: true });
    await page.emulateMedia({ media: "screen" });
    expect(await celulas.nth(3).evaluate(td => td.offsetWidth)).toBe(larguraEmTela);
    const texto = execFileSync("pdftotext", ["-layout", "-", "-"], { input: pdf, encoding: "utf8" });
    const folhas = texto.split("\f").filter(folha => folha.trim());
    expect(folhas.length).toBeGreaterThan(1);
    for (const folha of folhas) {
      expect(folha).toMatch(/Receita histórica|Receita[^\S\n]*\n[^\n]*histórica/);
      expect(folha.match(/Registro-\d{2}/g)?.length).toBeGreaterThanOrEqual(3);
    }
    expect(texto.match(/Registro-\d{2}/g)).toEqual(registros);
    expect(texto.match(/R\$ [\d.]+,\d{2}/g)).toEqual(registros.map((_, i) => valores[i % 2]));
  });
}
