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

test("A4 conserva a linha, o intervalo sem leitura e o ponto avulso nos dois temas", async ({page}) => {
  await page.clock.setFixedTime(new Date("2026-12-13T15:00:00-03:00"));
  await page.route("**/api/central/v1/sessao", route => route.fulfill({json:{
    ambientes:["homologacao"], papel:"convidado_metricas", hub_disponivel:false, metricas_farma:true,
  }}));
  await page.route("**/api/central/v1/metricas/vendas?*", route => {
    const params=new URL(route.request().url()).searchParams;
    const inicio=params.get("inicio"),fim=params.get("fim");
    const venda={pedidos:1,produtos_centavos:9876543210000,frete_centavos:12,faturamento_centavos:9876543210012};
    const totais=Object.fromEntries(Object.entries(venda).map(([k,v])=>[k,3*v]));
    return route.fulfill({json:{inicio,fim,segmento:"FARMA",sintetico:true,fonte:"data_studio_producao",
      revisao:"f3f4cbfd-eb3d-4c37-973c-b17190c3fe27",versao:61,totais,
      dias:[inicio,"2026-12-02","2026-12-05"].map(data=>({data,...venda}))}});
  });
  await page.goto("/#metricas");
  await expect(page.locator(".metricas-detail tbody tr")).toHaveCount(3);
  await page.emulateMedia({media:"print"});
  await page.addStyleTag({content:"@media print {html {width:186mm !important}}"});
  await page.evaluate(()=>document.fonts.ready);
  for (const [tema,width] of [["claro",1280],["grafite",390]]) {
    await page.setViewportSize({width,height:844});
    await page.evaluate(tema=>document.documentElement.dataset.tema=tema,tema);
    const cor = tema === "grafite" ? [1,203,198] : [0,81,250];
    // A linha liga 1 e 2, o ponto representa o dia 5.
    await expect.poll(()=>page.locator("canvas.metricas-chart").evaluate((canvas, cor)=>{
      const {width,height}=canvas;
      const pixels=canvas.getContext("2d").getImageData(0,0,width,height).data;
      const colunas=new Set();
      for(let i=0;i<pixels.length;i+=4)
        if(pixels[i]===cor[0] && pixels[i+1]===cor[1] && pixels[i+2]===cor[2] && pixels[i+3]>180)
          colunas.add(i/4%width);
      const grupos=[];
      for(const x of [...colunas].sort((a,b)=>a-b)) {
        if (!colunas.has(x-1)) grupos.push(0);
        grupos[grupos.length-1]++;
      }
      return grupos.map(n=>n>12 ? "linha" : "ponto");
    },cor)).toEqual(["linha","ponto"]);
    const pdf=await page.pdf({preferCSSPageSize:true,printBackground:true});
    const bbox=execFileSync("pdftotext",["-bbox","-","-"],{input:pdf,encoding:"utf8"});
    const y=palavra=>Number(bbox.match(new RegExp('<word [^>]*yMin="([0-9.]+)"[^>]*>'+palavra+'</word>'))?.[1]);
    const topo=Math.ceil(y("ponto")+12), altura=Math.floor(y("01/12")-topo);
    expect(altura).toBeGreaterThan(80);
    const imagem=execFileSync("pdftoppm",["-singlefile","-r","72","-x","72","-y",String(topo),
      "-W","280","-H",String(altura),"-"],{input:pdf});
    expect(imagem.includes(Buffer.from(cor))).toBe(true);
    const texto=execFileSync("pdftotext",["-layout","-","-"],{input:pdf,encoding:"utf8"});
    expect(texto).not.toContain("Delivery fechado");
    const diario=texto.split("Vendas por dia").at(-1).split("Cobertura por dia")[0];
    expect(diario).not.toContain("03/12/2026");
    for(const data of ["01","02","05"]) {
      const linha=diario.split("\n").find(l=>l.includes(data+"/12/2026"));
      expect(linha).toContain("R$ 98.765.432.100,00");
      expect(linha).toContain("R$ 98.765.432.100,12");
    }
  }
});

test("Vendas preserva o último centavo do maior inteiro seguro na tela e em A4", async ({ page }) => {
  await page.clock.setFixedTime(new Date("2026-12-13T15:00:00-03:00"));
  await page.route("**/api/central/v1/sessao", route => route.fulfill({ json: {
    ambientes:["homologacao"], papel:"convidado_metricas", hub_disponivel:false, metricas_farma:true,
  }}));
  await page.route("**/api/central/v1/metricas/vendas?*", route => {
    const params = new URL(route.request().url()).searchParams;
    const inicio = params.get("inicio"), fim = params.get("fim");
    const totais = {pedidos: 3, produtos_centavos: 9007199254740987, frete_centavos: 4,
      faturamento_centavos: Number.MAX_SAFE_INTEGER};
    return route.fulfill({json: {
      inicio, fim, segmento:"FARMA", sintetico:true, fonte:"data_studio_producao",
      revisao:"f3f4cbfd-eb3d-4c37-973c-b17190c3fe27", versao:61, totais, dias:[{data:inicio,...totais}],
    }});
  });
  await page.goto("/#metricas");
  await expect(page.locator(".metricas-detail tbody tr")).toHaveCount(1);
  await page.evaluate(() => document.fonts.ready);
  const tabela = await page.locator(".metricas-detail").innerText();
  const pdf = await page.pdf({preferCSSPageSize:true, printBackground:true});
  const texto = execFileSync("pdftotext", ["-layout","-","-"], {input:pdf, encoding:"utf8"});
  for (const valor of ["90.071.992.547.409,91","90.071.992.547.409,87"]) {
    expect(tabela).toContain(valor);
    expect(texto.split("Vendas por dia").at(-1)).toContain("R$ " + valor);
  }
});

test("A impressão distingue datas sem cobertura e fechamento comprovado", async ({ page }) => {
  await page.clock.setFixedTime(new Date("2026-12-14T15:00:00-03:00"));
  await page.route("**/api/central/v1/sessao", route => route.fulfill({ json: {
    ambientes: ["homologacao"], papel: "convidado_metricas", hub_disponivel: false, metricas_farma: true,
  }}));
  await page.route("**/api/central/v1/metricas/vendas?*", route => {
    const params = new URL(route.request().url()).searchParams;
    const venda = { pedidos: 1, produtos_centavos: 9888, frete_centavos: 13, faturamento_centavos: 9901 };
    return route.fulfill({ json: {
      inicio: params.get("inicio"), fim: params.get("fim"), segmento: "FARMA", sintetico: true,
      fonte: "data_studio_producao", revisao: "f3f4cbfd-eb3d-4c37-973c-b17190c3fe27", versao: 61,
      totais: venda, dias: [{ data: "2026-12-05", ...venda }],
      cobertura: { dias: Array.from({length: 12}, (_, i) => {
        const n = i + 1;
        const data = `2026-12-${String(n).padStart(2, "0")}`;
        if (n === 6) return { data, situacao: "sem_cobertura", funcionamento: "fechado" };
        if (n === 7) return { data, situacao: "completo", funcionamento: "fechado" };
        if (n === 8) return { data, situacao: "completo", funcionamento: "fechado", pedidos_pendentes: 1 };
        return { data, situacao: "parcial" };
      }) },
    }});
  });
  await page.goto("/#metricas");
  const area = page.getByRole("region", { name: "Cobertura por dia" });
  await expect(area).toContainText(/Sem cobertura.*06\/12\/2026.*13\/12\/2026/, { timeout: 2500 });
  await expect(area).toContainText(/Delivery fechado.*07\/12\/2026/);
  await expect(area).not.toContainText("08/12/2026");
  await expect(page.locator(".metricas-detail tbody")).toContainText("99,01");
  await page.emulateMedia({media: "print"});
  await page.addStyleTag({content: "@media print {html {width:186mm !important}}"});
  const pdf = await page.pdf({preferCSSPageSize: true});
  const texto = execFileSync("pdftotext", ["-layout", "-", "-"], { input: pdf, encoding: "utf8" });
  expect(texto).toMatch(/Sem cobertura.*06\/12\/2026.*13\/12\/2026/);
  expect(texto).toMatch(/Delivery fechado.*07\/12\/2026/);
  expect(texto).toContain("99,01");
});
