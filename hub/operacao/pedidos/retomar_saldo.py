"""Permite ao timer financeiro retomar janelas antigas entre recibos do n8n."""
import os
import shutil
import sys
import tempfile
from hashlib import sha256
from pathlib import Path

p = Path(sys.argv[1])
if sha256(p.read_bytes()).hexdigest() != "eb825de37bba272ccfaa85789e0370d48402ab7adf3503f318328ad0e80540c6":
    raise SystemExit("Versão do observador divergente")
s = p.read_text()
a = s.index("    if args:")
s = s[:a] + '''    if not args:
        now=datetime.now(zone)
        row=db.execute("select min(dia),max(dia) from janelas where tentado<?",
                       ((now-timedelta(minutes=15)).isoformat(),)).fetchone()
        if row[0]:
            args=['retomada-automatica-'+str(int(now.timestamp())//900),*row]
''' + s[a:]
compile(s,str(p),"exec")
with tempfile.NamedTemporaryFile(dir=p.parent,delete=False) as tmp:
    tmp.write(s.encode())
shutil.copymode(p,tmp.name)
backup=p.with_name("observar.antes-retomada-saldo.py")
if backup.exists():
    raise SystemExit("Já existe backup do observador")
shutil.copy2(p,backup)
os.replace(tmp.name,p)
print("RETOMADA_INSTALADA")
