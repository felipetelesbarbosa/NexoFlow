"""Instala o executor PET com duas filas, destinos privados e saída limitada às fontes."""
import json
import os
import secrets
import subprocess
from pathlib import Path

SQL_CONTROLE_JANELAS = "ALTER TABLE janelas ADD COLUMN IF NOT EXISTS controle_pet jsonb;"

SQL_PRONTIDAO_JANELAS = """DO $$ BEGIN
 IF NOT EXISTS (SELECT FROM pg_attribute WHERE attrelid=to_regclass('janelas')
      AND attname='controle_pet' AND atttypid='jsonb'::regtype AND NOT attisdropped AND NOT attnotnull)
    OR EXISTS (SELECT FROM janelas WHERE NOT fechado AND (
        COALESCE(controle_pet->>'id','')='' OR COALESCE(controle_pet->>'geracao','')=''
        OR jsonb_typeof(controle_pet->'tentativas') IS DISTINCT FROM 'number')
        AND NOT COALESCE((progresso IS NULL OR
            (NOT progresso ? '_nf_fila' AND progresso->'fila' = '[]'::jsonb))
            AND controle_pet @> '{"sem_identidade":true,"fila_embutida":false}'
            AND controle_pet->>'migracao_repasses' ~ '^[a-f0-9]{64}$'
            AND (controle_pet->>'atualizado_legado')::timestamptz = atualizado, false)) THEN
    RAISE EXCEPTION 'Migração dos repasses PET pendente';
 END IF;
END $$;"""


def cmd(*args,data=None):
    return subprocess.run(list(args),check=True,input=data,text=True,stdout=subprocess.PIPE).stdout.strip()
def arquivo(p,txt):
    if p.exists() and p.read_text()!=txt:
        raise RuntimeError("Configuração existente divergente: "+p.name)
    if not p.exists():
        p.write_text(txt)
def token(p):
    if not p.exists():
        p.write_text(secrets.token_urlsafe(36))
    return p.read_text().strip()
def sql(db,s):
    return cmd("docker","exec","-i","nexoflow-datastudio-piloto-postgres-1","sh","-c",
               'exec psql -X -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$1"', "psql",db,data=s)

def instalar():
    os.umask(0o077)
    base=Path(__file__).resolve().parent
    privado=base/"privado"
    fontes=(privado/"fontes.json").read_text()
    if set(json.loads(fontes)) != {"WENI_API_TOKEN", "FARMALIDER_API_TOKEN"}:
        raise ValueError("Configuração de fontes PET divergente")
    # Sub-redes exclusivas do projeto. Docker recusa interseções com redes existentes.
    networks={"fontes":{"internal":True,"ipam":{"config":[{"subnet":"10.249.212.0/28"}]}},
              "orquestracao":{"internal":True,"ipam":{"config":[{"subnet":"10.249.212.16/28"}]}},
              "internet":{"ipam":{"config":[{"subnet":"10.249.212.32/28"}]}},
              "postgres":{"internal":True,"ipam":{"config":[{"subnet":"10.249.212.48/28"}]}}}
    proxy=base/"squid.conf"
    arquivo(proxy,"""http_port 10.249.212.2:3128
acl executores src 10.249.212.3/32 10.249.212.4/32
acl tunnel method CONNECT
acl weni dstdomain -n flows.weni.ai
acl farma dstdomain -n api.farmalider.net.br
acl tls port 443
acl pedidos port 3200
http_access allow executores tunnel weni tls
http_access allow executores tunnel farma pedidos
http_access deny all
cache deny all
access_log none
cache_store_log none
cache_log /dev/stderr
pid_filename /tmp/squid.pid
coredump_dir /tmp
""")
    proxy.chmod(0o644)
    services={"saida-pets":{"image":cmd("docker","inspect","-f","{{.Config.Image}}","nf-farma-transfer-prod-fonte-proxy"),
              "entrypoint":["/usr/sbin/squid"],"command":["-N","-f","/config/squid.conf"],"user":"13:13","read_only":True,"cap_drop":["ALL"],"security_opt":["no-new-privileges:true"],
              "restart":"unless-stopped","networks":{"fontes":{"ipv4_address":"10.249.212.2"},"internet":{}},
              "volumes":[str(proxy)+":/config/squid.conf:ro"],"tmpfs":["/tmp"],"logging":{"options":{"max-size":"2m","max-file":"2"}}}}
    for ambiente,tag,ip in (("homologacao","hml",3),("producao","prod",4)):
        pasta=privado/tag
        pasta.mkdir(exist_ok=True)
        papel="nf_pet_coleta_"+tag
        db="nexoflow_datastudio"+("_homologacao" if tag=="hml" else "")
        senha=token(pasta/"senha")
        token(pasta/"orquestrador")
        arquivo(pasta/"dsn","postgresql://"+papel+":"+senha+"@nexoflow-datastudio-piloto-postgres-1:5432/"+db+"?options=-csearch_path%3Dpet_coleta%2Cpg_catalog")
        arquivo(pasta/"fontes.json",fontes)
        sql(db,f"""BEGIN;
DO $$ BEGIN IF NOT EXISTS(SELECT FROM pg_roles WHERE rolname='{papel}') THEN
 CREATE ROLE {papel} LOGIN PASSWORD '{senha}' NOSUPERUSER NOCREATEROLE NOCREATEDB NOREPLICATION NOBYPASSRLS;
END IF; END $$;
CREATE SCHEMA IF NOT EXISTS pet_coleta; REVOKE ALL ON SCHEMA pet_coleta FROM PUBLIC;
SET LOCAL search_path=pet_coleta,pg_catalog;
CREATE TABLE IF NOT EXISTS pedidos(pedido text PRIMARY KEY,dia date NOT NULL,registro jsonb NOT NULL);
CREATE TABLE IF NOT EXISTS janelas(dia date PRIMARY KEY,progresso jsonb,fechado boolean NOT NULL,atualizado timestamptz NOT NULL);
{SQL_CONTROLE_JANELAS}
{SQL_PRONTIDAO_JANELAS}
CREATE TABLE IF NOT EXISTS lgpd_pendente(uid uuid PRIMARY KEY,retomar timestamptz DEFAULT now() NOT NULL);
CREATE TABLE IF NOT EXISTS cursores(nome text PRIMARY KEY,instante timestamptz NOT NULL);
CREATE TABLE IF NOT EXISTS recibos(rotina text,execucao text,resultado jsonb NOT NULL,PRIMARY KEY(rotina,execucao));
GRANT CONNECT ON DATABASE {db} TO {papel}; GRANT USAGE ON SCHEMA pet_coleta TO {papel};
GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA pet_coleta TO {papel};
COMMIT;""")
        volumes=[]
        for nome in ("dsn","orquestrador","fontes.json"):
            p=pasta/nome
            os.chown(p,0,10001)
            p.chmod(0o440)
            volumes.append(str(p)+":/run/pet/"+nome+":ro")
        for nome in ("executor.py","leitura_diaria.py"):
            p=base/nome
            p.chmod(0o644)
            volumes.append(str(p)+":/pet/"+nome+":ro")
        services["pet-"+tag]={"image":cmd("docker","inspect","-f","{{.Config.Image}}","nf-farma-rotinas-prod-farma-rotinas-prod-1"),
            "restart":"unless-stopped","user":"10001:10001","read_only":True,"cap_drop":["ALL"],"security_opt":["no-new-privileges:true"],
            "entrypoint":["python","-m","uvicorn","executor:app","--app-dir","/pet","--host","0.0.0.0","--port","8000","--no-access-log"],
            "environment":{"AMBIENTE":ambiente,"PYTHONPATH":"/pet:/opt/hub:/opt/nexoflow/app:/opt/nexoflow","PYTHONDONTWRITEBYTECODE":"1"},"volumes":volumes,
            "tmpfs":["/tmp:rw,noexec,nosuid,size=100m"],"networks":{"fontes":{"ipv4_address":"10.249.212."+str(ip)},"orquestracao":{},"postgres":{}},
            "mem_limit":"320m","pids_limit":80,"depends_on":["saida-pets"],"logging":{"options":{"max-size":"2m","max-file":"2"}}}
    arq=base/"compose.json"
    arq.write_text(json.dumps({"name":"nexoflow-pets","networks":networks,"services":services},indent=2))
    cmd("docker","compose","-f",str(arq),"up","-d")
    banco="nexoflow-datastudio-piloto-postgres-1"
    rede_db="nexoflow-pets_postgres"
    atuais_db=json.loads(cmd("docker","inspect","-f","{{json .NetworkSettings.Networks}}",banco))
    if rede_db not in atuais_db:
        cmd("docker","network","connect","--alias",banco,rede_db,banco)
    rede="nexoflow-pets_orquestracao"
    atuais=json.loads(cmd("docker","inspect","-f","{{json .NetworkSettings.Networks}}","nexoflow-n8n-1"))
    if rede not in atuais:
        cmd("docker","network","connect",rede,"nexoflow-n8n-1")
    print("Executores privados instalados")
if __name__=="__main__":
    instalar()
