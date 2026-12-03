"""Integra retomada paginada ao publicador financeiro já instalado na VPS."""
import argparse
import fcntl
import hashlib
import os
import shutil
import tempfile
from pathlib import Path

HASHES = {
    "coletar.py": "3c68715a73e3c59e5173317fde1805cd9c91615342ddfd87a2292af91e1b04c3",
    "executar.py": "f8abb28399f6c7748cd58bd35772aa359a195b8c1ed2bfe357832138101e95e5",
}

LOOP = '''
        checkpoints = {}
        cobertura = {}
        from nexoflow_hub.farma_read_probe import EXTERNAL
        from order_history import empty_history_envelope
        for indice, (day, page, total) in enumerate(doc.get('janelas', [])):
            progresso = doc.get("checkpoints", {}).get(day)
            restante = len(doc["janelas"]) - indice
            limite = monotonic() + max(0, deadline - monotonic() - 3) / restante
            chamadas = Counter()
            def disponivel():
                return monotonic() < limite - 1 and sum(chamadas.values()) < 80
            def ler(q, p):
                try:
                    with client._get_session().get(EXTERNAL + "/api/Delivery/pedidos/farma",
                        params={"dataInicio": q.start, "dataFim": q.api_end, "limite": q.limit,
                                "pagina": p, "token": client.token}, timeout=max(1,min(12,limite-monotonic())),
                        allow_redirects=False) as resposta:
                        codigo = resposta.status_code
                        chamadas[str(codigo)] += 1
                        if codigo == 200:
                            return codigo, resposta.json()
                        return codigo, empty_history_envelope(codigo, resposta.text, p, q.limit)
                except Exception:
                    chamadas["leitura_indisponivel"] += 1
                    return 0, None
            try:
                progresso, completo = ler_dia("FARMA", day, progresso, ler, accept, disponivel)
            except (ValueError, TypeError, KeyError):
                progresso, completo = None, False
            checkpoints[day] = None if completo else progresso
            observado = progresso["total"] if progresso else None
            cobertura[day] = dict(total=observado, lidos=len(progresso["lidos"]) if progresso else 0,
                                  completo=completo, chamadas=dict(chamadas))
            windows.append([day, None if completo else 1, observado, "conferido" if completo else "em_retomada"])
'''

def alterar(nome, texto, helper):
    if nome == "coletar.py":
        a = texto.index("        for day")
        b = texto.index("    reasons.update", a)
        texto = texto[:a] + LOOP + texto[b:]
        texto = texto.replace("def collect(doc):", helper + "\n\ndef collect(doc):")
        return texto.replace("reler=pending,janelas=windows", "reler=pending,janelas=windows,checkpoints=checkpoints,cobertura=cobertura")
    a = texto.index("    args=dict(")
    texto = texto[:a] + '''    db.execute("create table if not exists leitura_diaria(dia text primary key, progresso text not null)")
    salvos = dict(db.execute("select dia,progresso from leitura_diaria"))
''' + texto[a:]
    texto = texto.replace("links=links,janelas=windows)", "links=links,janelas=windows,checkpoints={d:json.loads(salvos[d]) for d,_,_ in windows if d in salvos})")
    a = texto.index("        for day,page,total,reason")
    texto = texto[:a] + '''        for dia,progresso in doc["checkpoints"].items():
            if progresso is None:
                db.execute("delete from leitura_diaria where dia=?",(dia,))
            else:
                db.execute("insert into leitura_diaria values(?,?) on conflict(dia) do update set progresso=excluded.progresso",
                           (dia,json.dumps(progresso)))
''' + texto[a:]
    return texto.replace("report=dict(execucao=run,", "report=dict(execucao=run,cobertura=doc['cobertura'],")

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("diretorio", type=Path)
    parser.add_argument("--aplicar", action="store_true")
    args = parser.parse_args()
    base = args.diretorio.resolve()
    helper = Path(__file__).with_name("leitura_diaria.py").read_text()
    with (base/"fila.sqlite3.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        candidatos = {}
        for nome, esperado in HASHES.items():
            arq = base/nome
            if hashlib.sha256(arq.read_bytes()).hexdigest() != esperado:
                raise SystemExit("Versão divergente: " + nome)
            novo = alterar(nome, arq.read_text(), helper)
            compile(novo, nome, "exec")
            candidatos[nome] = novo
        if args.aplicar:
            backup = Path(tempfile.mkdtemp(prefix="backup-paginacao-",dir=base))
            for nome in candidatos:
                shutil.copy2(base/nome, backup/nome)
            try:
                for nome, conteudo in candidatos.items():
                    tmp = backup/(nome+".novo")
                    tmp.write_text(conteudo)
                    shutil.copymode(base/nome, tmp)
                    os.replace(tmp,base/nome)
            except BaseException:
                for nome in candidatos:
                    shutil.copy2(backup/nome,base/nome)
                raise
            print("INSTALADO",backup.name)
        else:
            print("VALIDADO")

if __name__ == "__main__":
    main()
