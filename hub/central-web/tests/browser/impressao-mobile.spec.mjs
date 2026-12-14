import { execFileSync } from "node:child_process";
import { devices, expect, test } from "@playwright/test";

function lerPdf(pdf) {
  return execFileSync("pdftotext", ["-layout", "-", "-"], { input: pdf, encoding: "utf8" });
}

test("O PDF móvel mantém a paginação A4, os valores e o tema escolhido", async ({ browser, baseURL }) => {
  const linhas = Array.from({ length: 70 }, (_, i) => "Registro-" + String(i + 1).padStart(2, "0"));
  const pdfs = [];
  for (const perfil of [
    { viewport: { width: 1280, height: 900 } },
    { ...devices["Pixel 7"] },
  ]) {
    const contexto = await browser.newContext({ ...perfil, baseURL });
    try {
      const pagina = await contexto.newPage();
      await pagina.goto("/");
      await pagina.evaluate((linhas) => {
        document.body.innerHTML = `<div class="metricas-page"><main>
          <div class="metricas">
            <header class="metricas-heading"><h1>Relatório de teste</h1></header>
            <section class="metricas-section metricas-detail">
              <h2>Registros por campanha</h2>
              <div class="metricas-table-wrap">
                <table class="metricas-table metricas-report-table">
                  <thead><tr><th>Registro</th><th>Canal</th><th>Investimento</th>
                    <th>Conversas</th><th>Pedidos</th><th>Receita</th></tr></thead>
                  <tbody>${linhas.map(id => `<tr><th scope="row">${id}</th>
                    <td>Mensagem</td><td>R$ 433,86</td><td>2</td><td>1</td><td>R$ 312,20</td>
                  </tr>`).join("")}</tbody>
                </table>
              </div>
            </section>
          </div>
        </main></div>`;
      }, linhas);
      await pagina.evaluate(() => document.fonts.ready);
      const primeiraFolha = lerPdf(await pagina.pdf({ preferCSSPageSize: true })).split("\f")[0];
      const total = primeiraFolha.match(/Registro-\d{2}/g).length + 1;
      // Acrescentar uma linha além do espaço da primeira folha reproduz
      // a continuação com uma única linha, independentemente da fonte instalada.
      await pagina.locator("tbody").evaluate((corpo, total) => {
        Array.from(corpo.rows).slice(total).forEach(linha => linha.remove());
      }, total);
      for (const tema of ["claro", "grafite"]) {
        await pagina.evaluate(tema => document.documentElement.dataset.tema = tema, tema);
        const pdf = await pagina.pdf({ preferCSSPageSize: true });
        const texto = lerPdf(pdf);
        const folhas = texto.split("\f").filter(folha => folha.trim());
        expect(folhas.length).toBeGreaterThan(1);
        for (const folha of folhas) {
          expect(folha).toContain("Investimento");
          expect(folha.match(/Registro-\d{2}/g)?.length).toBeGreaterThanOrEqual(3);
        }
        for (let numero = 1; numero <= folhas.length; numero++) {
          const margem = execFileSync("pdftoppm", [
            "-f", String(numero), "-singlefile", "-r", "72", "-x", "2", "-y", "2", "-W", "1", "-H", "1", "-",
          ], { input: pdf });
          expect([...margem.subarray(-3)], `Fundo da folha ${numero}, tema ${tema}`).toEqual(
            tema === "grafite" ? [15, 19, 25] : [255, 255, 255],
          );
        }
        expect(texto.match(/Registro-\d{2}/g)).toEqual(linhas.slice(0, total));
        expect(texto.match(/R\$ 433,86/g)).toHaveLength(total);
        expect(texto.match(/R\$ 312,20/g)).toHaveLength(total);
        pdfs.push(texto);
      }
    } finally {
      await contexto.close();
    }
  }
  expect(pdfs).toEqual(Array(4).fill(pdfs[0]));
});
