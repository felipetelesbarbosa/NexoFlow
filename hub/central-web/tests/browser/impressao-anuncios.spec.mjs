import { expect, test } from "@playwright/test";
import { mkdir } from "node:fs/promises";
import { execFileSync } from "node:child_process";
import { join } from "node:path";

for (const extenso of [false, true]) {
  test(`Anúncios em A4 preservam os centavos e a procedência ${extenso ? "em várias páginas" : "nas oito larguras"}`, async ({ page }) => {
    test.setTimeout(120000);
    await page.clock.setFixedTime(new Date("2026-12-13T15:00:00-03:00"));
    const destino = process.env.NF_ADS_TEST_DIR;
    if (destino) await mkdir(destino, { recursive: true });
    const valor = {
      conta: "101", moeda: extenso ? "KWD" : "BRL", fuso: "America/Noronha", atribuicao: "7 dias",
      investimento: extenso ? "123456789.123" : "433.86", conversas: "93", pedidos: 2,
      receita_centavos: extenso ? 98765432100 : 31220, compradores: 1, primeiras_compras: 0,
      cpa_centavos: 21693, roas: "0.72", cac_centavos: extenso ? 12345678912 : 43386,
      cobertura_parcial: true, conversas_parciais: false,
    };
    const anuncios = Array.from({length: extenso ? 48 : 1}, (_, i) => ({
      ...valor, anuncio: String(100 + i).padEnd(25, "7"),
      campanha: extenso ? "Campanha extensa " + "A".repeat(55) + " " + i : "Campanha de teste",
    }));
    await page.route("**/api/central/v1/sessao", route => route.fulfill({ json: {
      ambientes: ["homologacao"], papel: "convidado_metricas", hub_disponivel: false, metricas_farma: true,
    } }));
    await page.route("**/api/central/v1/metricas/**", route => {
      const p = new URL(route.request().url()).searchParams;
      return route.fulfill({ json: {
        inicio: p.get("inicio"), fim: p.get("fim"), segmento: "FARMA", sintetico: true,
        fonte: "data_studio_producao", revisao: "f3f4cbfd-eb3d-4c37-973c-b17190c3fe27", versao: 15,
        totais: [{ ...valor, anuncio: null, campanha: null }], anuncios, anuncios_limitados: false,
      } });
    });
    await page.goto("/#metricas/anuncios");
    const tabela = page.getByRole("region", { name: "Resultados por anúncio" }).locator("table");
    await expect(tabela.locator("tbody tr")).toHaveCount(anuncios.length);
    await page.emulateMedia({media:"print"});
    // Área útil A4 após as duas margens de 12 mm.
    await page.addStyleTag({content:"@media print {html {width:186mm !important}}"});
    await page.evaluate(() => document.fonts.ready);
    for (const width of extenso ? [390] : [320,390,430,740,844,932,1024,1280]) {
      await page.setViewportSize({width, height: 844});
      const falhas = await tabela.evaluate(table => {
        const problemas = [];
        if (table.scrollWidth > table.parentElement.clientWidth + 1) problemas.push("largura");
        for (const row of table.tBodies[0].rows) {
          for (const indice of [2, 5, 7]) {
            const cell = row.cells[indice], range = document.createRange();
            range.selectNodeContents(cell);
            if (range.getClientRects().length !== 1 || cell.scrollWidth > cell.clientWidth + 1)
              problemas.push(cell.textContent);
          }
        }
        return problemas;
      });
      expect(falhas).toEqual([]);
      await expect(page.locator(".metricas-heading")).toContainText("Dados simulados");
      await expect(page.locator(".metricas")).not.toContainText("Dados reais da VPS");
      const pdf = await page.pdf({ preferCSSPageSize: true, printBackground: true,
        path: destino ? join(destino, extenso ? "extenso.pdf" : `anuncios-${width}.pdf`) : undefined });
      expect(pdf.length).toBeGreaterThan(5000);
      // Verificar os cartões no próprio PDF. Uma ocorrência na tabela não vale para o resumo.
      const texto = execFileSync("pdftotext", ["-layout", "-", "-"], { input: pdf, encoding: "utf8" });
      const cartoes = texto.split("Resultados por anúncio")[0].split("Apuração")[0];
      const valores = extenso
        ? ["KWD 123.456.789,123", "R$ 987.654.321,00", "R$ 123.456.789,12"]
        : ["R$ 433,86", "R$ 312,20", "R$ 433,86"];
      for (const valor of new Set(valores)) {
        expect(cartoes.split(valor).length - 1, valor).toBe(valores.filter(v => v === valor).length);
      }
      const estouros = await page.locator(".metricas-kpis .metrica-card p").evaluateAll(valores =>
        valores.filter(p => p.scrollWidth > p.clientWidth + 1).map(p => p.textContent));
      expect(estouros).toEqual([]);
    }
  });
}

for (const marca of ["FARMA","PET"]) {
  test("Impressão de seis colunas mantém os centavos de " + marca, async ({ page }) => {
    test.setTimeout(90000);
    await page.goto("/");
    await page.emulateMedia({media:"print"});
    await page.addStyleTag({content:"@media print {html {width:186mm !important}}"});
    for (const [largura,linhas] of [...[320,390,430,740,844,932,1024,1280].map(w=>[w,1]),[390,48],[844,48]]) {
      await page.setViewportSize({width:largura,height:844});
      // Reproduz o contrato servido sem trocar a tabela de oito colunas da referência.
      await page.evaluate(({marca,linhas})=>{
        const corpo = "<tr><th>Campanha " + marca + "</th><td>Mensagem</td><td>R$ 123.456.789,12</td><td>93</td><td>2</td><td>R$ 987.654.321,00</td></tr>";
        document.body.innerHTML = '<main class="metricas"><section aria-label="Resultados por anúncio"><table class="metricas-table metricas-report-table">' +
          "<thead><tr><th>Anúncio</th><th>Canal</th><th>Investimento</th><th>Conversas</th><th>Pedidos</th><th>Receita</th></tr></thead>" +
          "<tbody>" + corpo.repeat(linhas) + "</tbody></table></section></main>";
      },{marca,linhas});
      const resultado = await page.locator("table").evaluate(t => {
        const moeda = Array.from(t.querySelectorAll("tbody td:nth-child(3),tbody td:nth-child(6)"));
        return moeda.filter(c=>{
          const r=document.createRange();
          r.selectNodeContents(c);
          return r.getClientRects().length === 1 && c.scrollWidth <= c.clientWidth+1 &&
            getComputedStyle(c).whiteSpace==="nowrap" && t.scrollWidth<=t.parentElement.clientWidth+1;
        }).length;
      });
      expect(resultado).toEqual(2*linhas);
      const pdf=await page.pdf({preferCSSPageSize:true});
      const texto=execFileSync("pdftotext",["-layout","-","-"],{input:pdf,encoding:"utf8"});
      for (const valor of ["R$ 123.456.789,12","R$ 987.654.321,00"]) expect(texto.split(valor).length-1).toBe(linhas);
    }
  });
}

test("Investimento ausente impede índices antigos na tela e no PDF, sem apagar a receita", async ({page}) => {
  await page.clock.setFixedTime(new Date("2026-12-13T15:00:00-03:00"));
  await page.route("**/api/central/v1/sessao",route=>route.fulfill({json:{
    ambientes:["homologacao"],papel:"convidado_metricas",hub_disponivel:false,metricas_farma:true,
  }}));
  let gasto=null;
  await page.route("**/api/central/v1/metricas/**",route=>{
    const p=new URL(route.request().url()).searchParams;
    const grupo={
      conta:"101",moeda:"BRL",fuso:"America/Belem",atribuicao:"7 dias",
      investimento:gasto,conversas:null,pedidos:2,receita_centavos:31220,compradores:1,
      primeiras_compras:1,novos_clientes_historicos:1,cpa_centavos:gasto===null?21693:0,
      cac_centavos:gasto===null?43386:0,cac_historico_centavos:gasto===null?43386:0,
      roas:"0.72",cobertura_parcial:true,conversas_parciais:true,
    };
    return route.fulfill({json:{
      inicio:p.get("inicio"),fim:p.get("fim"),segmento:"FARMA",sintetico:true,fonte:"data_studio_producao",
      revisao:"f3f4cbfd-eb3d-4c37-973c-b17190c3fe27",versao:15,anuncios_limitados:false,
      totais:[{...grupo,anuncio:null,campanha:null}],anuncios:[{...grupo,anuncio:"11",campanha:"Exemplo"}],
    }});
  });
  await page.goto("/#metricas/anuncios");
  const cards=page.getByRole("region",{name:"Indicadores de anúncios"});
  await expect(cards).toContainText("Investimento pendente");
  await expect(cards.locator("article").filter({hasText:"Cálculo pendente"})).toHaveCount(4,{timeout:2000});
  await expect(page.getByRole("row",{name:/Exemplo/})).toContainText("Cálculo pendente");
  const imprimir=async()=>execFileSync("pdftotext",["-layout","-","-"],{
    input:await page.pdf({preferCSSPageSize:true,printBackground:true}),encoding:"utf8",
  });
  const pendente=await imprimir();
  expect(pendente).toContain("312,20");
  expect(pendente).not.toMatch(/433,86|216,93|0,72×|R\$\s*0,00/);
  gasto="0.00";
  await page.reload();
  await expect(cards).toContainText("Sem investimento");
  await expect(cards.locator("article").filter({hasText:/R\$\s*0,00/})).toHaveCount(4);
  expect(await imprimir()).not.toContain("0,72×");
});
