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
