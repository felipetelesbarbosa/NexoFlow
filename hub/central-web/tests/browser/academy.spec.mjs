import { expect, test } from "@playwright/test";

for (const theme of ["claro","grafite"]) {
  for (const width of [375, 1440]) {
    test(`Academy no Hub e ajuda do Métricas sem Hub em ${width}px, ${theme}`, async ({page}) => {
      await page.setViewportSize({width,height:900});
      await page.addInitScript(value => localStorage.setItem("nexoflow.central.tema",value),theme);
      await page.goto("/?academy=1#documentacao");
      await expect(page.locator("html")).toHaveAttribute("data-tema",theme);
      const academy = page.getByRole("region",{name:"Academy do NexoFlow"});
      const lessons = academy.locator(".ac-list button");
      await expect(lessons).toHaveCount(11);
      await expect(academy.locator("video")).toHaveAttribute("src",/01\.mp4$/);
      await academy.getByRole("searchbox").fill("primeira resposta");
      await lessons.first().click();
      await expect(academy.locator("video")).toHaveAttribute("src",/09\.mp4$/);
      await expect(academy.locator("track")).toHaveAttribute("src",/09\.vtt$/);
      await expect.poll(()=>page.evaluate(()=>document.body.scrollWidth)).toBeLessThanOrEqual(width);
      await academy.getByText("Consultar Manual do NexoFlow").click();
      await expect(page.getByRole("heading",{name:"Manual do NexoFlow",exact:true})).toBeVisible();

      const calls = [];
      await page.route("**/api/central/v1/**", route => {
        const path = new URL(route.request().url()).pathname;
        if (path.endsWith("/sessao")) return route.fulfill({json:{
          ambientes:["homologacao"], papel:"convidado_metricas", hub_disponivel:false, metricas_farma:true,
        }});
        if (!path.endsWith("/metricas/vendas")) calls.push(path);
        return route.fulfill({status:503});
      });
      await page.goto("/#metricas");
      await page.reload();
      await page.getByRole("button",{name:"Ajuda do Métricas"}).click();
      const dialog = page.getByRole("dialog",{name:"Central de aprendizagem"});
      await dialog.getByRole("button",{name:/Academy/}).click();
      await expect(dialog.locator("video")).toHaveAttribute("src",/02\.mp4$/);
      await dialog.getByText("Consultar Manual do NexoFlow").click();
      await expect(dialog.locator("details[open] summary").first()).toHaveText("Vendas");
      await expect.poll(()=>dialog.evaluate(el=>el.scrollWidth-el.clientWidth)).toBeLessThanOrEqual(1);
      await page.keyboard.press("Escape");
      await expect(dialog).toBeHidden();
      await expect(page).toHaveURL(/#metricas$/);
      expect(calls).toEqual([]);
    });
  }
}

for(const theme of ["claro","grafite"]) {
  for(const [width,height] of [[320,568],[375,667],[390,844],[430,932],[768,1024],[1024,540],[1366,620],[1440,760],[1920,900],[844,390],[683,340]]) {
    test(`Academy e Ajuda em ${width}x${height} · ${theme}`, async ({page})=>{
      await page.setViewportSize({width,height});
      await page.addInitScript(t=>localStorage.setItem("nexoflow.central.tema",t),theme);
      await page.goto("/?academy=1#documentacao");
      const cover=page.locator(".ac-cover");
      await expect(cover).toBeVisible();
      const fits=()=>page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth);
      expect(await fits()).toBeTruthy();
      await page.locator(".ac-list>button").nth(4).click();
      await expect(cover).toContainText("Produtos mais vendidos");
      expect(await cover.evaluate(el=>el.scrollHeight<=el.clientHeight+1&&el.scrollWidth<=el.clientWidth+1)).toBeTruthy();
      await page.getByRole("button",{name:"Anterior",exact:true}).click();
      await expect(page.locator(".ac-list [aria-current]")).toHaveText(/Pedidos dos clientes/);
      await page.getByRole("searchbox").fill("nenhuma-aula-xyz");
      await page.getByRole("button",{name:"Limpar pesquisa",exact:true}).click();
      await expect(page.locator(".ac-list>button")).toHaveCount(11);
      if(width>=1024){
        const nav=page.locator(".sidebar nav");
        expect(await nav.evaluate(el=>el.getBoundingClientRect().bottom<=innerHeight)).toBeTruthy();
        await expect(page.locator(".aside-bottom")).toBeInViewport();
      }
      await page.route("**/api/central/v1/sessao",r=>r.fulfill({json:{ambientes:["homologacao"],hub_disponivel:true,metricas_farma:true}}));
      await page.goto("/#metricas");
      await page.reload();
      await page.getByRole("button",{name:"Ajuda do Métricas"}).click();
      await page.getByRole("button",{name:/Problemas comuns/}).click();
      await expect(page.locator("dialog details[open]").last()).toContainText("Acesso restrito");
      await page.keyboard.press("Escape");
      await expect(page.getByRole("dialog")).toHaveCount(0);
      expect(await fits()).toBeTruthy();
      await expect(page.locator("html")).toHaveAttribute("data-tema",theme);
    });
  }
}

test("reprodução com teclado, legendas, atalhos, retomada e conclusão isolada",async({page})=>{
  await page.goto("/?academy=1#documentacao");
  const v=page.locator("video");
  await page.getByRole("button",{name:"Legendas",exact:true}).click();
  await page.locator(".ac-cover").press("Enter");
  await expect.poll(()=>v.evaluate(v=>!v.paused&&v.currentTime>0)).toBeTruthy();
  await expect.poll(()=>v.evaluate(v=>v.textTracks[0].mode)).toBe("showing");
  await v.press("Space");
  await expect.poll(()=>v.evaluate(v=>v.paused)).toBeTruthy();
  await page.getByText("Transcrição e atalhos por trecho").click();
  await page.locator(".ac-line").nth(4).click();
  await expect.poll(()=>v.evaluate(v=>v.currentTime)).toBeGreaterThan(20);
  await page.locator(".ac-next").click();
  await page.locator(".ac-resume").click();
  await expect.poll(()=>v.evaluate(v=>v.currentTime)).toBeGreaterThan(20);
  await v.evaluate(v=>{v.currentTime=v.duration-.25});
  await expect(page.locator(".ac-progress progress")).toHaveAttribute("value","1");
  await page.getByText("Consultar Manual do NexoFlow").click();
  await page.locator(".docs-tabs").getByText("Academy").click();
  await expect(page.locator(".ac-progress progress")).toHaveAttribute("value","1");
  await page.reload();
  await expect(page.locator(".ac-progress progress")).toHaveAttribute("value","0");
});

test("vídeo indisponível, nova tentativa e transcrição acessível",async({page})=>{
  await page.route("**/01.mp4",route=>route.abort());
  await page.goto("/?academy=1#documentacao");
  await expect(page.locator(".ac-screen [role=alert]")).toBeVisible();
  await page.getByText("Transcrição e atalhos por trecho").click();
  await expect(page.locator(".ac-line").first()).toBeVisible();
  await page.unroute("**/01.mp4");
  await page.getByRole("button",{name:"Tente novamente"}).click();
  await expect.poll(()=>page.locator("video").evaluate(v=>v.readyState)).toBeGreaterThan(0);
  await expect(page.locator(".ac-cover")).toBeVisible();
});

test("Ajuda preserva a tela e não aparece na impressão",async({page})=>{
  await page.route("**/api/central/v1/sessao",r=>r.fulfill({json:{ambientes:["homologacao"],hub_disponivel:false,metricas_farma:true}}));
  await page.goto("/?ambiente=homologacao#metricas");
  const help=page.getByRole("button",{name:"Ajuda do Métricas"});
  await expect(help).toBeVisible();
  const values=()=>page.locator("main input, main select").evaluateAll(items=>items.map(el=>el.value));
  const before=await values();
  await help.click();
  await page.getByRole("button",{name:/^Manual do NexoFlow/}).click();
  await page.getByRole("searchbox").fill("frete");
  await expect(page.getByText("Vendas",{exact:true}).last()).toBeVisible();
  await page.emulateMedia({media:"print"});
  await expect(page.locator(".nfLearn")).toBeHidden();
  await page.emulateMedia({media:"screen"});
  await expect(page.getByRole("dialog")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(help).toBeFocused();
  expect(await values()).toEqual(before);
  await expect(page).toHaveURL(/ambiente=homologacao#metricas$/);
});

for(const theme of ["claro","grafite"]){
  for(const width of [320,1366]){
    test(`Capa estável e tempos da transcrição alinhados · ${theme} · ${width}`, async({page})=>{
      await page.setViewportSize({width,height:920});
      await page.addInitScript(t=>localStorage.setItem("nexoflow.central.tema",t),theme);
      const verify=async root=>{
        await root.locator(".ac-list>button").nth(2).click();
        const cover=root.locator(".ac-cover");
        await page.mouse.move(1,1);
        const colors=()=>cover.evaluate(el=>[getComputedStyle(el).background,getComputedStyle(el.querySelector("strong")).color]);
        const base=await colors();
        expect(base[0]).toContain("gradient");
        expect(base[1]).toBe("rgb(255, 255, 255)");
        await cover.hover();
        expect(await colors()).toEqual(base);
        await root.getByText("Transcrição e atalhos por trecho").click();
        const lines=root.locator(".ac-line");
        await expect(lines).toHaveCount(11);
        const sizes=await lines.evaluateAll(rows=>rows.map(row=>{
          const [time,body]=row.children;
          return [time.getBoundingClientRect().left,body.getBoundingClientRect().left,
            time.getBoundingClientRect().height<=parseFloat(getComputedStyle(time).lineHeight)+1,
            row.scrollWidth<=row.clientWidth+1];
        }));
        for(const [x,y,oneLine,fits] of sizes){
          expect([x,y]).toEqual(sizes[0].slice(0,2));
          expect(oneLine&&fits).toBeTruthy();
        }
      };
      await page.goto("/?academy=1#documentacao");
      await verify(page.locator(".academy"));
      await page.route("**/api/central/v1/sessao",r=>r.fulfill({json:{ambientes:["homologacao"],hub_disponivel:false,metricas_farma:true}}));
      await page.goto("/#metricas");
      await page.reload();
      await page.getByRole("button",{name:"Ajuda do Métricas"}).click();
      await page.getByRole("button",{name:/^Academy/}).click();
      await verify(page.locator("dialog .academy"));
    });
  }
}
