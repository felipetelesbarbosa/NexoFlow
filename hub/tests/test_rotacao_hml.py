import sqlite3

from nexoflow_hub.rotacao_incremental_hml import SELECAO


def test_falha_na_primeira_posicao_nao_bloqueia_as_demais():
    db = sqlite3.connect(":memory:")
    db.executescript("""
        CREATE TABLE recibos(etapa TEXT);
        CREATE TABLE tickets(id INTEGER, contato TEXT, abertura TEXT,
                             encerramento TEXT, motivo TEXT, pedido TEXT);
    """)
    db.executemany("INSERT INTO tickets VALUES(?,NULL,NULL,'2026-12-01','FARMALIDER_CONSULTA_INDISPONIVEL',NULL)",
                   [(n,) for n in range(16)])
    for etapa in range(2):
        primeiras = set()
        for rodada in range(16):
            lote = db.execute(SELECAO, ("2026-12-15", 2)).fetchall()
            assert len({item[0] for item in lote}) == 2
            primeiras.add(lote[0][0])
            db.execute("INSERT INTO recibos VALUES('incremental')")
        assert len(primeiras) == (16 if etapa == 0 else 9)
        if etapa == 0:
            db.execute("INSERT INTO tickets VALUES(99,NULL,NULL,'2026-12-01','AGUARDANDO',NULL)")
        else:
            assert 99 in primeiras
    db.close()
