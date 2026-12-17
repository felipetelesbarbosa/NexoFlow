import {test} from "node:test";
import {readFileSync, statSync} from "node:fs";
import assert from "node:assert/strict";
const catalog = JSON.parse(readFileSync("src/academy-lessons.ts","utf8").split(" = ")[1].trim().slice(0,-1));
test("Academy oferece as 11 aulas, transcrições e arquivos para o player",()=>{
  assert.equal(new Set(catalog.map(l=>l.title)).size,11);
  assert.equal(catalog.length,11);
  for(const [i,lesson] of catalog.entries()){
    assert.equal(lesson.id,String(i+1).padStart(2,"0"));
    assert.ok(lesson.duration>0 && lesson.duration<=300);
    const src="public/assets/academy-v1/"+lesson.id;
    for (const ext of [".mp4",".jpg"]) assert.ok(statSync(src+ext).size>1000);
    const text=readFileSync(src+".vtt","utf8");
    assert.ok(text.startsWith("WEBVTT"));
    assert.ok(text.includes("Manual"));
    let last=-1;
    for(const s of lesson.segments){
      assert.ok(s.at>last && s.at<lesson.duration);
      last=s.at;
      assert.ok(text.replace(/WEBVTT|[\d:.]+ --> [\d:.]+/g,"").replace(/\s+/g," ").includes(s.text));
    }
  }
});

test("legendas legíveis, sincronizadas com os capítulos e sem sobreposição",()=>{
  const ms=t=>t.split(":").reduce((v,part)=>v*60+Number(part),0)*1000;
  for (const {id,segments,duration} of catalog) {
    const cues=readFileSync("public/assets/academy-v1/"+id+".vtt","utf8").trim().split(/\n\n/).slice(1);
    let end=0;
    const starts=new Set();
    for (const cue of cues) {
      const [time,...lines]=cue.split("\n");
      const [a,b]=time.split(" --> ").map(t=>Math.round(ms(t)));
      starts.add(a);
      assert.ok(a>=end && b-a>=1000 && b<=duration*1000,id+" "+time);
      assert.ok(lines.length<=2 && lines.every(line=>line.length>0 && line.length<=40),cue);
      assert.ok(lines.join(" ").length*1000<=20*(b-a),cue);
      end=b;
    }
    for (const s of segments) assert.ok(starts.has(Math.round(s.at*1000)),id+" "+s.at);
  }
});

test("as 11 demonstrações usam H.264 em Full HD",()=>{
  for (const {id} of catalog) {
    const file = readFileSync("public/assets/academy-v1/"+id+".mp4");
    const stsd = file.indexOf("stsd");
    assert.ok(stsd > 0, id);
    // A primeira entrada de descrição da faixa de vídeo é uma VisualSampleEntry.
    const entry = stsd + 12;
    assert.equal(file.toString("ascii", entry + 4, entry + 8), "avc1", id);
    assert.equal(file.readUInt16BE(entry + 32), 1920, id);
    assert.equal(file.readUInt16BE(entry + 34), 1080, id);
  }
});

test("Métricas preserva os campos dos relatórios e da planilha de comentários",()=>{
  const {kpis,tables}=JSON.parse(readFileSync("tools/academy-metricas.json","utf8"));
  assert.deepEqual(kpis.map(row=>row.length),[4,4,6,3,3,7,7,0,9,3,6]);
  assert.equal(kpis[0][3],"Ticket médio");
  assert.equal(kpis[1][3],"Frete");
  assert.equal(kpis[6][6],"CAC do período");
  assert.equal(kpis[10][5],"LTV");
  const expected={
    resumo:"Data|Delivery|Faturamento",
    vendas:"Data|Pedidos|Produtos|Frete|Faturamento",
    destaque:"Cliente|Pedidos|Receita",
    clientes:"Cliente|Pedidos|Receita|Ticket médio|Última compra",
    pedidos:"Cliente|Emissão|Referência do pedido|Produtos|Quantidade|Valor do pedido",
    ranking:"Produto|Código|Unidades|Receita",
    abc:"Produto|Código|Receita|Participação acumulada|Classe",
    pares:"Produto|Comprado junto com|Pedidos",
    ads:"Campanha|Identificação do anúncio|Investimento|Conversas|Pedidos|Receita",
    atribuicao:"Campanha|Identificação do anúncio|Data da conversa|Emissão do pedido|Vínculo|Receita",
    csat:"Atendente|Avaliações|Notas 4 e 5|CSAT|Nota média",
    xlsx:"Data da avaliação|Horário da avaliação|Cliente|Nota|Comentário",
    base:"Cliente|Contatos|Situação|Pedidos|Receita histórica|Última compra",
    cidade:"Cidade|Contatos",
    canais:"Canal|Contatos",
    idade:"Faixa etária|Contatos",
  };
  for(const [id,order] of Object.entries(expected)){
    assert.deepEqual(tables[id].columns,order.split("|"),id);
  }
  const script=catalog[6].segments.map(s=>s.text).join(" ");
  assert.doesNotMatch(script,/cartão de novos clientes|dois primeiros cartões/i);
  assert.match(readFileSync("src/academy.tsx","utf8"),/compradores distintos, inclusive os recorrentes/);
});
