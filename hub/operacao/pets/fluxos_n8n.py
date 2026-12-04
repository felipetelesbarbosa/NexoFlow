"""Importa os fluxos PET no projeto n8n existente, com credencial exclusiva por ambiente."""
import argparse
import json
import subprocess
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5


def docker(*args, conteudo=None):
    return subprocess.run(["docker","exec","-i","-u","node","nexoflow-n8n-1",*args],
                          input=conteudo, text=True, capture_output=True, check=True).stdout


def importar(tipo, documentos, projeto):
    tmp = "/tmp/nexoflow-pet-" + uuid4().hex + ".json"
    try:
        docker("sh","-c",'umask 077; cat > "$1"',"pet",tmp,conteudo=json.dumps(documentos))
        docker("n8n","import:"+tipo,"--input="+tmp,"--projectId="+projeto)
    finally:
        docker("rm","-f",tmp)


def fluxo(ambiente, rotina, objetivo, cron, cred):
    tag = "hml" if ambiente=="Homologação" else "prod"
    nome = f"Pets Líder · {objetivo} · {ambiente}"
    wid = "Pet" + rotina.title() + tag.title()
    def node(chave,nome,tipo,versao,x,y,param):
        return dict(id=str(uuid5(NAMESPACE_URL,wid+"/"+chave)),name=nome,type="n8n-nodes-base."+tipo,
                    typeVersion=versao,position=[x,y],parameters=param)
    agenda = node("agenda","Agendamento","scheduleTrigger",1.2,0,0,{"rule":{"interval":[{"field":"cronExpression","expression":cron}]}})
    manual = node("manual","Executar agora","manualTrigger",1,0,180,{})
    http = node("exec","Consultar executor Pets","httpRequest",4.2,250,40,{
        "method":"POST","url":f"http://pet-{tag}:8000/v1/{rotina}","authentication":"genericCredentialType",
        "genericAuthType":"httpHeaderAuth","sendHeaders":True,"headerParameters":{"parameters":[
            {"name":"X-N8N-Execution-Id","value":"={{ $execution.id }}"}]},"options":{"timeout":300000}})
    http["credentials"]={"httpHeaderAuth":cred}
    destinos={"main":[[{"node":http["name"],"type":"main","index":0}]]}
    return dict(id=wid,name=nome,active=False,nodes=[agenda,manual,http],connections={
        agenda["name"]:destinos,manual["name"]:destinos},settings={"timezone":"America/Belem","executionOrder":"v1"})


def main():
    p=argparse.ArgumentParser()
    p.add_argument("projeto")
    p.add_argument("ambiente",choices=("hml","prod"))
    p.add_argument("--importar", action="store_true")
    args=p.parse_args()
    label="Homologação" if args.ambiente=="hml" else "Produção"
    tag=args.ambiente
    cred={"name":"Pets Líder · Executor exclusivo · "+label,"id":"PetExecutor"+tag.title()}
    rotinas=[("incremental","Incremental de pedidos oficiais","7,37 * * * *"),
             ("noturno","Fechamento noturno de pedidos","12 0 * * *"),
             ("lgpd","Sincronizar grupos LGPD","4,19,34,49 * * * *")]
    documentos=[fluxo(label,*r,cred) for r in rotinas]
    if args.importar:
        chave=(Path(__file__).parent/"privado"/tag/"orquestrador").read_text().strip()
        importar("credentials",[{**cred,"type":"httpHeaderAuth","data":{"name":"Authorization","value":"Bearer "+chave}}],args.projeto)
        importar("workflow",documentos,args.projeto)
    for documento in documentos:
        print(documento["id"],documento["name"])


if __name__=="__main__":
    main()
