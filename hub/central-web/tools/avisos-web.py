"""Adaptação reversível da imagem Web completa. Executar em diretório privado."""
import hashlib
import pathlib

base = pathlib.Path(".")
PathCSS = base / "avisos.css"
js = base / "original.js"
html = base / "index.html"
def digest(b):
    return hashlib.sha256(b).hexdigest()

def exigir(ok):
    if not ok:
        raise ValueError("A base ou o contrato mudou. Reconciliar antes de publicar.")

exigir(digest(js.read_bytes()) == "bb29f21ac3a87eb3cadb82045da62b4eda04aa778f91ceba23ae24bc9916da6e")
exigir(digest(html.read_bytes()) == "bceca94209d6217888d55f33c1aa02439bcf813331e6f11e2be69d2362d4833e")
s = js.read_text()
def trocar(inicio, final, texto):
    global s
    exigir(s.count(inicio) == 1)
    i = s.index(inicio)
    j = s.index(final, i)
    s = s[:i] + texto + s[j:]

# Manter o detalhe de cobertura e o controle de expansão originais.
trocar('function sC({c:e,segmento})', '(0,De.jsxs)("div",{className:"delivery-cobertura-controle"', '''
function sC({c:e,segmento,inicio,fim,totais}){
 let [a,t]=(0,dd.useState)(false),o=(0,dd.useId)();
 const avisos=nfAvisos.mensagens(e,segmento,inicio,fim);
 return e?(0,De.jsxs)("section",{className:"delivery-cobertura","aria-label":"Cobertura da conciliação",children:[
 avisos.map((texto,idx)=>(0,De.jsx)("p",{role:"status",children:texto},idx)),
''')
trocar('let Dr=j?.destino==="vendas"||j?.destino==="pedidos-por-cliente"?', ',Ve=semBaseFarma', '''
const nfAtivo=["resumo","vendas","abc","produtos","clientes","pedidos-por-cliente"].includes(o)
 && (l==="farma"&&j?.dados?.segmento==="FARMA"||l==="pets"&&j?.dados?.segmento==="PET");
const nfCob=nfAvisos.useAvisos($,nfAtivo?j.dados:undefined,Qt()?"producao":"homologacao",o,!!(h||d||e),
 signal=>l==="pets"?nfPetSharedRequest("vendas",new URLSearchParams(u),signal):qm("/api/central/v1/metricas/vendas?"+fl(new URLSearchParams(u)),signal),
 ()=>{if(!Ha && !e && !h && !d)ui(n=>n+1)});
if(Ye&&nfCob.cobertura&&Ye.cobertura!==nfCob.cobertura)Ye={...Ye,cobertura:nfCob.cobertura};
let Dr=nfCob.cobertura''')
trocar('l==="farma"&&j?.dados?.segmento==="FARMA"&&["clientes","produtos","abc"].includes(j.destino)', 'j&&E&&(0,k.jsx)', '''
nfCob.aviso&&(0,k.jsx)("p",{className:"panel metricas-section",role:"status",children:nfCob.aviso}),
Dr&&(0,k.jsx)(sC,{c:Dr,segmento:j.dados.segmento,inicio:u.inicio,fim:u.fim,totais:nfCob.totais}),''')
pos=s.index('(0,De.jsx)("p",{children:"Se a venda e o valor')
end=s.index('(0,De.jsx)("ol"',pos)
exigir(end-pos<800)
s=s[:pos]+"""
(0,De.jsx)("dl",{className:"nf-recibos",children:nfAvisos.detalhes(e,segmento,inicio,fim,totais).map(([label,val])=>
 (0,De.jsxs)("div",{children:[(0,De.jsx)("dt",{children:label}),(0,De.jsx)("dd",{children:val})]},label))}),
(0,De.jsx)("p",{children:"Uma venda confirmada já entra no total, mesmo sem tag na Weni. Identificar o comprador ou o atendimento depois não soma a venda novamente. Pedidos cancelados ficam fora do faturamento."}),
"""+s[end:]
# A consulta de publicação existente em produção continua ativa. HML e
# Analytics também precisam de atualização mesmo sem mudança do UUID.
s=s.replace('if(!Qt()||h||d||!y||!A&&!p)return;', 'if(h||d||!y||!A&&!p||(!Qt()&&!["vendas","clientes","pedidos-por-cliente","produtos","abc"].includes(A)))return;')
s=s.replace('fetch("/api/central/v1/metricas/publicacao?ambiente=producao",','fetch("/api/central/v1/metricas/publicacao?ambiente="+(Qt()?"producao":"homologacao"),')
exigir(s.count('function sC(')==1 and 'let Dr=nfCob.cobertura' in s)
exigir("28/11/2026" not in s and "datasPendentes" not in s)
extra = (base / "avisos.js").read_text()
exigir("var nfAvisos=" in extra and "useAvisos" in extra)
out = (extra + "\n" + s).encode()
nome = "avisos-" + digest(out+PathCSS.read_bytes())[:12]
arquivo = nome + ".js"
antigo = "academy-metricas-f54cb63538ae.js"
exigir(html.read_text().count(antigo) == 1)
pagina = html.read_text().replace(antigo, arquivo).replace("</head>", '<link rel="stylesheet" href="/assets/'+nome+'.css"></head>')
exigir(nome+".css" in pagina)
for fase in ("hml", "prod"):
    pasta = base / fase
    pasta.mkdir(exist_ok=False)
    tag = nome + ("-hml" if fase == "hml" else "")
    (pasta / "asset").write_text(tag)
    (pasta / arquivo).write_bytes(out)
    (pasta / (nome+".css")).write_bytes(PathCSS.read_bytes())
    (pasta / (nome + ".html")).write_text(pagina)
    if fase == "prod":
        (pasta / "index.html").write_text(pagina)
    origem = "nexoflow-local/central-web:academy-metricas-f54cb63538ae"
    destino = "/usr/share/nginx/html/"
    linhas = ["FROM " + origem, "COPY " + arquivo + " " + destino + "assets/",
              "COPY *.css " + destino + "assets/", "COPY *.html " + destino]
    (pasta / "Dockerfile").write_text("\n".join(linhas) + "\n")
    for f in pasta.glob("*.*"):
        f.chmod(0o644)
print(nome, digest(pagina.encode()))
