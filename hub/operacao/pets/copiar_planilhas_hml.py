"""Copia as três planilhas PET para staging privado em homologação em uma transação."""
import argparse
import csv
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen


def fetch(url, token, **params):
    req=Request(url+"?"+urlencode(params),headers={"Authorization":"Bearer "+token})
    with urlopen(req,timeout=120) as stream:
        return json.load(stream)

def exportar(cfg, arquivo):
    token, livros=cfg["acesso"],cfg["livros"]
    if set(livros)!={"dashboard","operacao","historico"} or len(set(livros.values()))!=3:
        raise ValueError("Raízes inválidas")
    def url(book):
        return "https://sheets.googleapis.com/v4/spreadsheets/"+book
    def linhas(book, aba):
        nome="'"+aba.replace("'","''")+"'"
        return fetch(url(book)+"/values/"+quote(nome,safe=""),token,valueRenderOption="UNFORMATTED_VALUE").get("values",[])
    def marco():
        man=linhas(livros["dashboard"],"NexoFlow_Continuidade")
        configs=[json.loads(r[2]) for r in man if r[0]=="config"]
        if len(configs)!=1 or configs[0]["segment"]!="PET" or set(configs[0]["roots"].values())!=set(livros.values()):
            raise ValueError("Manifesto fora do segmento")
        pub=configs[0]["history_publication"]
        if pub["state"]!="READY" or any(json.loads(r[2]).get("state")!="READY" for r in man if r[0]=="estado"):
            raise ValueError("Publicação em andamento")
        books=set(livros.values())|{json.loads(r[2])["book_id"] for r in man if r[0]=="parte"}
        ver={b:fetch("https://www.googleapis.com/drive/v3/files/"+b,token,fields="version,trashed",supportsAllDrives="true") for b in books}
        if any(v.get("trashed") or not v.get("version") for v in ver.values()):
            raise ValueError("Versão da origem indisponível")
        return pub["revision"],man,ver
    rev,manifesto,versoes=marco()
    papeis={bid:n for n,bid in livros.items()}
    tabelas=[]
    wr=csv.writer(arquivo)
    for b in sorted(versoes):
        papel=papeis.get(b,"continuacao_"+hashlib.sha256(b.encode()).hexdigest()[:16])
        meta=fetch(url(b),token,fields="sheets(properties(title)),developerMetadata(metadataKey)")
        if any(m.get("metadataKey")=="nexoflow_continuation_writer_v1" for m in meta.get("developerMetadata",[])):
            raise ValueError("Planilha com reserva de escrita")
        for sheet in meta["sheets"]:
            aba=sheet["properties"]["title"]
            vs=linhas(b,aba)
            h=hashlib.sha256()
            for pos,vals in enumerate(vs,1):
                raw=json.dumps(vals,ensure_ascii=False,separators=(",",":"),allow_nan=False)
                h.update(raw.encode()+b"\n")
                wr.writerow([papel,aba,pos,raw])
            tabelas.append((papel,aba,len(vs),h.hexdigest()))
    if marco()!=(rev,manifesto,versoes):
        raise ValueError("Origem mudou durante a leitura")
    return rev,sorted(tabelas)

def importar(cfg,container):
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as tmp:
        tabela=Path(tmp)/"linhas.csv"
        with tabela.open("w",newline="") as f:
            rev,abas=exportar(cfg,f)
        corte=hashlib.sha256((rev+json.dumps(abas)).encode()).hexdigest()
        args=["docker","exec","-i",container,"sh","-c",
              'exec psql -X -q -U "$POSTGRES_USER" -d nexoflow_datastudio_homologacao -v ON_ERROR_STOP=1 "$@"',
              "psql","-v","corte="+corte,"-v","rev="+rev]
        sql=Path(tmp)/"carga.sql"
        with sql.open("wb") as f:
            def line(s):
                f.write((s+"\n").encode())
            line("""BEGIN;
SELECT pg_advisory_xact_lock(hashtext('mig_pets_sheets'));
CREATE SCHEMA IF NOT EXISTS pet_migracao;
REVOKE ALL ON SCHEMA pet_migracao FROM PUBLIC;
CREATE TABLE IF NOT EXISTS pet_migracao.cortes(corte text PRIMARY KEY,revisao text NOT NULL,abas jsonb NOT NULL,criado timestamptz DEFAULT now());
CREATE TABLE IF NOT EXISTS pet_migracao.linhas(corte text REFERENCES pet_migracao.cortes,livro text,aba text,posicao int,dados jsonb NOT NULL,PRIMARY KEY(corte,livro,aba,posicao));
CREATE TEMP TABLE fonte(livro text,aba text,posicao int,dados jsonb NOT NULL) ON COMMIT DROP;
COPY fonte FROM STDIN WITH (FORMAT csv);""")
            import shutil
            with tabela.open("rb") as fonte:
                shutil.copyfileobj(fonte,f)
            line(r"\.")
            line("CREATE TEMP TABLE manifesto(dados jsonb) ON COMMIT DROP;")
            line("COPY manifesto FROM STDIN WITH (FORMAT csv);")
            import io
            s=io.StringIO()
            csv.writer(s).writerow([json.dumps(abas,ensure_ascii=False)])
            f.write(s.getvalue().encode())
            line(r"\.")
            line("""INSERT INTO pet_migracao.cortes(corte,revisao,abas) SELECT :'corte',:'rev',dados FROM manifesto ON CONFLICT DO NOTHING;
INSERT INTO pet_migracao.linhas SELECT :'corte',f.* FROM fonte f ON CONFLICT DO NOTHING;
COMMIT;""")
        with sql.open("rb") as stdin:
            subprocess.run(args,stdin=stdin,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True)
        print(json.dumps(dict(revisao=rev,corte=corte,abas=len(abas),linhas_com_cabecalhos=sum(a[2] for a in abas))))
if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("credencial_temporaria",type=Path)
    p.add_argument("postgres")
    a=p.parse_args()
    importar(json.loads(a.credencial_temporaria.read_text()),a.postgres)
