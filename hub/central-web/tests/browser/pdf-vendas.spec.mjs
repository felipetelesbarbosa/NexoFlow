import { test, expect } from "@playwright/test";
import { build } from "esbuild";
import { mkdir, readFile } from "node:fs/promises";
import { join } from "node:path";

// A montagem sintética usa a apresentação real. Nenhuma rota nova ou dado
// de sessão é necessário para verificar o segundo segmento.
async function abrirRelatorio(page) {
  const { outputFiles } = await build({
    stdin: {
      contents: `
        import React from "react";
        import { createRoot } from "react-dom/client";
        import { flushSync } from "react-dom";
        import { lerVendas, RelatorioVendas } from "./src/metricas";
        const root = createRoot(document.querySelector("main"));
        window.exibir = (dados, segmento) => {
          const vendas = lerVendas(dados, dados, segmento);
          flushSync(() => root.render(<RelatorioVendas ambiente="homologacao" segmento={segmento} vendas={vendas} />));
        };
      `,
      resolveDir: process.cwd(), loader: "tsx",
    },
    define: { "process.env.NODE_ENV": '"production"' },
    loader: { ".css": "empty" }, bundle: true, write: false, jsx: "automatic",
  });
  const assets = (await readFile("dist/index.html", "utf8")).match(/href="(\/assets\/[^"]+\.css)"/)[1];
  await page.route("**/ensaio", route => route.fulfill({ contentType: "text/html", body:
    `<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
     <link rel="stylesheet" href="${assets}"><body class="metricas-page"><main></main></body></html>`
  }));
  await page.goto("/ensaio");
  await page.addScriptTag({ content: outputFiles[0].text });
  await page.clock.setFixedTime(new Date("2027-01-03T14:00:00Z"));
}

function exemplo(segmento, inicio, tamanho, tipo) {
  const dias = [], cobertura = { dias: [] };
  const totais = { pedidos: 0, produtos_centavos: 0, frete_centavos: 0, faturamento_centavos: 0 };
  for (let i = 0; i < tamanho; i++) {
    const data = new Date(Date.parse(inicio) + 86400000 * i).toISOString().slice(0, 10);
    const ausente = tipo === "ausente" || (tamanho > 10 && i === 5);
    const parcial = tipo === "parcial" || (tamanho > 10 && i === 9);
    cobertura.dias.push({ data, situacao: ausente ? "sem_cobertura" : parcial ? "parcial" : "completo",
      ...(parcial ? { vinculos_pendentes: 1 } : {}) });
    if (ausente || tipo === "zero") continue;
    const produtos_centavos = 120000 + i * 15000 + (i % 3) * 24540;
    const linha = { data, pedidos: i + 10, produtos_centavos, frete_centavos: 3150, faturamento_centavos: produtos_centavos + 3150 };
    dias.push(linha);
    for (const k of Object.keys(totais)) totais[k] += linha[k];
  }
  return { segmento, inicio, fim: cobertura.dias.at(-1).data, dias, totais, cobertura,
    ...(segmento === "PET" ? { fonte: "postgresql_pet", revisao: "incremental:1234", versao: null } :
      { fonte: "data_studio_producao", revisao: "c18195bf-9a62-42f1-ad55-5fdac45f99cf", versao: 42 }) };
}

test("FARMA cancela a impressão quando só a versão muda durante o preparo", async ({ page }) => {
  await abrirRelatorio(page);
  const dados = exemplo("FARMA", "2026-12-12", 1, "completo");
  const impressoes = await page.evaluate(async relatorio => {
    let chamadas = 0;
    window.print = () => { chamadas++; };
    window.exibir(relatorio, "FARMA");
    document.querySelector(".metricas-export button").click();
    window.exibir({ ...relatorio, versao: relatorio.versao + 1 }, "FARMA");
    await document.fonts.ready;
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    return chamadas;
  }, dados);
  expect(impressoes).toBe(0);
  await expect(page.getByText("Revisão publicada v43")).toBeVisible();
  await expect(page.getByRole("button", { name: "Imprimir" })).toBeEnabled();
});

for (const segmento of ["FARMA", "PET"]) {
  test(`Vendas ${segmento} bloqueia emissão futura e respeita a virada do dia em Belém`, async ({ page }) => {
    await abrirRelatorio(page);
    await page.clock.setFixedTime(new Date("2026-12-14T02:59:59Z"));
    const dados = exemplo(segmento, "2026-12-13", 2, "completo");
    const exibir = report => page.evaluate(r => window.exibir(r, r.segmento), report);
    await expect(exibir(dados)).rejects.toThrow(/emissão futura em Belém/);
    await expect(page.locator(".metricas")).toHaveCount(0);
    const parcial = exemplo(segmento, "2026-12-13", 1, "completo");
    parcial.fim = dados.fim;
    parcial.cobertura.dias.push(dados.cobertura.dias[1]);
    await exibir(parcial);
    await page.emulateMedia({ media: "print" });
    const amanha = page.locator(".metricas-table tbody tr").last();
    await expect(amanha).toContainText("Data futura");
    await expect(amanha.locator("td")).toHaveText(["—", "—", "—", "—"]);
    await page.clock.setFixedTime(new Date("2026-12-14T03:00:00Z"));
    await exibir(dados);
    await expect(amanha).toContainText("Dia em andamento");
    await expect(amanha.locator("td").first()).toHaveText("11");
  });

  test(`Vendas ${segmento} recusa inconsistências diárias mesmo com totais conciliados`, async ({page}) => {
    await abrirRelatorio(page);
    for (const [pedidos, produtos, frete] of [[0, 0, 500], [0, 100, 0], [0, -500, 500], [1, 100, -50], [1, -50, 100]]) {
      const data = exemplo(segmento, "2026-11-30", 2, "completo");
      const segundo = data.dias[1];
      const valores = { pedidos, produtos_centavos: produtos, frete_centavos: frete, faturamento_centavos: produtos + frete };
      for (const campo of Object.keys(valores)) {
        data.totais[campo] += valores[campo] - segundo[campo];
        segundo[campo] = valores[campo];
      }
      await expect(page.evaluate(report => window.exibir(report, report.segmento), data)).rejects.toThrow(/incompatível/);
    }
    await expect(page.locator(".metricas")).toHaveCount(0);
  });

  test(`A4 ${segmento} preserva proporções, revisão, dias sem dados e paginação`, async ({page}) => {
    test.setTimeout(180000);
    await abrirRelatorio(page);
    const destino = process.env.NF_PDF_TEST_DIR;
    if (destino) await mkdir(destino, { recursive: true });
    const periodos = [
      ["2026-12-06", 1, segmento === "FARMA" ? "ausente" : "zero"],
      ["2026-12-08", 1, segmento === "FARMA" ? "completo" : "zero"],
      ["2026-12-12", 1, "parcial"], ["2026-11-30", 2, "parcial"], ["2026-12-01", 31, "completo"],
    ];
    for (const [w, h] of [[320, 740], [390, 844], [430, 932], [1280, 1024]]) {
      for (const [width, height] of [[w,h],[h,w]]) {
        await page.setViewportSize({width, height});
        for (const [inicio, n, tipo] of periodos) {
          const data = exemplo(segmento, inicio, n, tipo);
          await page.evaluate(report => window.exibir(report, report.segmento), data);
          await page.evaluate(() => document.fonts.ready);
          const cards = page.locator(".metricas-kpis");
          if (tipo === "ausente") {
            await expect(cards).not.toContainText("0,00");
            await expect(page.locator(".metricas")).not.toContainText("Fechado");
            await expect(page.locator(".metricas-empty")).toContainText("Sem cobertura");
          }
          if (tipo === "zero") await expect(cards).toContainText("0,00");
          await expect(page.locator(".metricas-chart svg.nf-curva")).toHaveCount(n > 1 ? 1 : 0);
          if (n === 31) {
            // A lacuna do dia 6 não pode virar zero nem ser ligada por uma reta.
            const d = await page.locator(".nf-curva path").getAttribute("d");
            expect(d.match(/M/g)).toHaveLength(2);
          }
          await page.emulateMedia({media: "print"});
          await expect(page.locator(".nf-edicao-impressa")).toContainText(data.revisao);
          expect(await page.locator(".metricas-table tbody tr").count()).toEqual(n);
          if (n > 1) {
            const razao = await page.locator("svg.nf-curva").evaluate(node => {
              const m = node.getScreenCTM();
              return m.a/m.d;
            });
            expect(razao).toBeCloseTo(1, 3);
            await expect(page.locator("svg.nf-curva-compacta")).toBeHidden();
          }
          const options = {preferCSSPageSize:true, printBackground:true};
          if (destino) options.path = join(destino, [segmento,inicio,width,height].join("_") + ".pdf");
          const pdf = await page.pdf(options);
          const folhas = pdf.toString("latin1").match(/\/Type\s*\/Page\b/g)?.length;
          if (n > 10) expect(folhas).toBeGreaterThan(1);
          else expect(folhas).toBe(1);
          await page.emulateMedia({media:"screen"});
          await expect(page.locator(".metricas-export")).toBeVisible();
        }
      }
    }
    const trocado = exemplo(segmento,"2026-12-12",1,"completo");
    expect(await page.evaluate(data => {
      try { window.exibir(data, data.segmento === "FARMA" ? "PET" : "FARMA"); }
      catch { return "recusado"; }
    }, trocado)).toBe("recusado");
  });
}
