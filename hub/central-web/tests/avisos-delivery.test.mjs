import assert from "node:assert/strict";
import { test } from "node:test";
import { build } from "esbuild";
const result = await build({entryPoints:["src/avisos-delivery.ts"], bundle:true, format:"esm", write:false});
const { mensagens, detalhes, useAvisos } = await import("data:text/javascript;base64," + Buffer.from(result.outputFiles[0].contents).toString("base64"));
const inicio = "2026-12-01";
const fim = "2026-12-02";
const dados = { pedidos: 2, faturamento_centavos: 12340 };
const c = { dias: [inicio,fim].map(data=>({data,situacao:"completo",pedidos_pendentes:0,vinculos_pendentes:0,quantidade_desconhecida:false})), janelas:[], recibos_indisponiveis:false };
test("FARMA e PET usam os mesmos campos sem deduzir repasses de vendas", () => {
  const campos = segmento=>detalhes(c,segmento,inicio,fim,dados);
  assert.deepEqual(campos("PET").map(x=>x[0]),campos("FARMA").map(x=>x[0]));
  assert.equal(campos("FARMA").length,6);
  assert.equal(campos("PET")[2][1],"Não informado");
  for(const seg of ["FARMA","PET"]) {
    assert.deepEqual(mensagens(c,seg,inicio,fim),[]);
    const parcial = {...c,janelas:[{inicio:fim,fim,fonte:"Analytics"}]};
    assert.match(mensagens(parcial,seg,inicio,fim)[0],/02\/12/);
    assert.doesNotMatch(mensagens(parcial,seg,inicio,fim)[0],/01\/12/);
    assert.match(campos(seg)[5][1],/Não informado/);
    const vinculo = {...c,dias:[{...c.dias[0],vinculos_pendentes:1,situacao:"parcial"},c.dias[1]]};
    assert.equal(mensagens(vinculo,seg,inicio,fim).length,1);
    assert.match(mensagens(vinculo,seg,inicio,fim)[0],/incluído no faturamento/);
  }
});
test("Troca de ambiente, segmento ou período impede reaproveitar uma consulta", async () => {
  const anterior = {document: globalThis.document, window: globalThis.window};
  const eventos = new Map();
  const janela = {addEventListener:(n,f)=>eventos.set(n,f),removeEventListener:n=>eventos.delete(n),
    setTimeout:fn=>{eventos.set("timer",fn);return 5},clearTimeout:()=>eventos.delete("timer"),hidden:false};
  globalThis.document = janela;
  globalThis.window = janela;
  try {
    for (const ambiente of ["producao","homologacao"]) for (const segmento of ["FARMA","PET"]) {
      let estado, encerrar, n = 0;
      const ref={segmento,ambiente,aba:"vendas",inicio,fim,revisao:"r1",totais:dados,cobertura:c};
      const react={useState:()=>[estado,e=>{estado=typeof e==="function"?e(estado):e}],useEffect:fn=>{encerrar=fn()}};
      const consulta=async()=>({ok:true,status:200,json:async()=>({...ref,...(++n===2?{segmento:"OUTRO"}:{})})});
      useAvisos(react,ref,ambiente,"vendas",false,consulta,()=>assert.fail());
      await eventos.get("timer")();
      assert.equal(estado.cobertura,c);
      await eventos.get("timer")();
      assert.match(estado.aviso,/Não foi possível/);
      assert.equal(estado.cobertura,c);
      encerrar();
      assert.equal(eventos.size,0);
    }
  } finally { Object.assign(globalThis,anterior); }
});
