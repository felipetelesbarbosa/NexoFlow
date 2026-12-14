import { expect, test } from "@playwright/test";
import { execFileSync } from "node:child_process";

for (const movimento of [false,true]) {
  test("Vendas em A4 " + (movimento ? "preservam o gráfico e as quantias extensas" : "não presumem fechamento"), async ({ page }) => {
    await page.clock.setFixedTime(new Date("2026-12-13T15:00:00-03:00"));
    await page.route("**/api/central/v1/sessao", route => route.fulfill({ json: {
      ambientes:["homologacao"], papel:"convidado_metricas", hub_disponivel:false, metricas_farma:true,
    }}));
    await page.route("**/api/central/v1/metricas/vendas?*", route => {
      const params=new URL(route.request().url()).searchParams;
      const inicio=params.get("inicio"), fim=params.get("fim");
      const zero={pedidos:0,produtos_centavos:0,frete_centavos:0,faturamento_centavos:0};
      const total=movimento ? {pedidos:2,produtos_centavos:98765432100,frete_centavos:12,faturamento_centavos:98765432112} : zero;
      return route.fulfill({json:{
        inicio,fim,segmento:"FARMA",sintetico:true,fonte:"data_studio_producao",
        revisao:"f3f4cbfd-eb3d-4c37-973c-b17190c3fe27",versao:61,
        totais:total,dias:[{data:inicio,...total},{data:fim,...zero}],
        cobertura:{dias:[{data:fim,situacao:"sem_cobertura",funcionamento:"fechado"}]},
      }});
    });
    await page.goto("/#metricas");
    const cards=page.getByRole("region",{name:"Indicadores de vendas"});
    await expect(cards).toBeVisible();
    await page.emulateMedia({media:"print"});
    await page.addStyleTag({content:"@media print {html {width:186mm !important}}"});
    await page.evaluate(()=>document.fonts.ready);
    for (const width of [390,1280]) {
      await page.setViewportSize({width,height:844});
      await expect(page.locator(".metricas-chart")).toHaveCount(movimento ? 1 : 0);
      await expect(page.locator(".metricas-detail tbody tr")).toHaveCount(movimento ? 1 : 0);
      if (movimento) {
        // A venda isolada tem de aparecer como ponto, sem ligação ao dia desconhecido.
        await expect.poll(()=>page.locator("canvas.metricas-chart").evaluate(canvas=>{
          const ctx=canvas.getContext("2d");
          const pixels=ctx.getImageData(0,0,canvas.width,canvas.height).data;
          let azuis=0;
          for(let i=0;i<pixels.length;i+=4)
            if(pixels[i]===0 && pixels[i+1]===81 && pixels[i+2]===250 && pixels[i+3]>200) azuis++;
          return azuis;
        })).toBeGreaterThan(5);
      }
      const pdf=await page.pdf({preferCSSPageSize:true,printBackground:true});
      const texto=execFileSync("pdftotext",["-layout","-","-"],{input:pdf,encoding:"utf8"});
      expect(texto).not.toContain("Delivery fechado");
      if (!movimento) {
        expect(texto).toContain("Sem cobertura de vendas");
        expect(texto).not.toMatch(/R\$\s*0,00/);
        expect(texto.match(/Em análise/g)).toHaveLength(4);
      } else {
        // Chromium também pode imprimir o canvas como vetores. Rasterizar a área
        // da série entre a legenda e as datas, sem incluir cartões ou barras.
        const bbox=execFileSync("pdftotext",["-bbox","-","-"],{input:pdf,encoding:"utf8"});
        const y=palavra=>Number(bbox.match(new RegExp('<word [^>]*yMin="([0-9.]+)"[^>]*>'+palavra+'</word>'))?.[1]);
        const topo=Math.ceil(y("ponto")+12), altura=Math.floor(y("01/12")-topo);
        expect(altura).toBeGreaterThan(80);
        const rgb=execFileSync("pdftoppm",["-singlefile","-r","72","-x","72","-y",String(topo),
          "-W","280","-H",String(altura),"-"],{input:pdf});
        expect(rgb.includes(Buffer.from([0,81,250]))).toBe(true);
        const resumo=texto.split("Evolução diária")[0];
        for (const valor of ["R$ 987.654.321,12","R$ 987.654.321,00"]) expect(resumo).toContain(valor);
        expect(texto).toContain("Dias sem registro ficam sem ponto");
      }
    }
  });
}
