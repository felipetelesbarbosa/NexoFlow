"""Adaptação exclusiva do seletor da fila legada de homologação."""
import sys
from hashlib import sha256
from pathlib import Path

ORIGEM = "d58e15dfaf8321655c0a229f3e94e832a7c0da152f1180d5f543700d23e72438"
SELECAO = '''WITH fila AS (
    SELECT id, contato, abertura, encerramento, motivo,
           row_number() OVER (PARTITION BY motivo ORDER BY encerramento,id) - 1 AS pos,
           count(*) OVER (PARTITION BY motivo) AS total,
           count(*) OVER () AS tamanho
    FROM tickets
    WHERE pedido IS NULL AND motivo IN ('AGUARDANDO','FARMALIDER_CONSULTA_INDISPONIVEL')
      AND encerramento <= ?
), ciclo AS (SELECT count(*) AS rodada FROM recibos WHERE etapa='incremental')
SELECT id,contato,abertura,encerramento FROM fila CROSS JOIN ciclo
ORDER BY (motivo='AGUARDANDO') = (rodada % 2),
         CASE WHEN motivo='AGUARDANDO' THEN pos
              ELSE (pos + total - (rodada / CASE WHEN tamanho=total THEN 1 ELSE 2 END) % total) % total END
LIMIT ?'''


def portar(dados: bytes) -> str:
    if sha256(dados).hexdigest() != ORIGEM:
        raise ValueError("Revisão HML divergente")
    fonte = dados.decode()
    inicio = fonte.index("SELECT id,contato,abertura,encerramento FROM tickets", fonte.index("def reconcile_incremental("))
    fim = fonte.index('"""', inicio)
    resultado = fonte[:inicio] + SELECAO + fonte[fim:]
    compile(resultado, "hybrid_reconciliation.py", "exec")
    return resultado


if __name__ == "__main__":
    codigo = portar(Path(sys.argv[1]).read_bytes())
    with Path(sys.argv[2]).open("x", encoding="utf-8") as arquivo:
        arquivo.write(codigo)
