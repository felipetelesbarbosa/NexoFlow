"""Gera em diretório privado a candidata para o executor PET observado na VPS."""

import argparse
from hashlib import sha256
from pathlib import Path

SHA_INSTALADO = "0afe461e66d172f7bc85e79653848665145590da911a7a7d6577140a32f2321d"


def portar(origem: bytes) -> str:
    if sha256(origem).hexdigest() != SHA_INSTALADO:
        raise ValueError("O executor diverge do inventário aprovado para o ensaio")
    codigo = origem.decode("utf-8")

    def trocar(antes: str, depois: str) -> None:
        nonlocal codigo
        if codigo.count(antes) != 1:
            raise ValueError("Âncora do porte não é única")
        codigo = codigo.replace(antes, depois, 1)

    trocar("from uuid import NAMESPACE_URL, uuid5", "from uuid import NAMESPACE_URL, uuid4, uuid5")
    trocar(
        "        if anterior:\n            anterior = {chave: valor for chave, valor in anterior.items() if chave != chave_fila} or None",
        '''        geracao = meta.get("geracao")
        invalidada = meta.get("geracao_invalidada")
        if anterior:
            anterior = {chave: valor for chave, valor in anterior.items() if chave != chave_fila} or None
        if dia not in checkpoints:
            geracao = uuid4().hex''',
    )
    trocar(
        '        item["dia"] = stamp\n        if recebeu_noturno:',
        '''        item["dia"] = stamp
        if geracao:
            item["geracao"] = geracao
        if recebeu_noturno:''',
    )
    trocar(
        '        if not ok:\n            meta["tentativas"] += 1\n            if noturno:',
        '''        # O recibo de consumo descreve o envio anterior. Se a leitura
        # invalidar a âncora, jamais emprestar essa prova ao progresso novo.
        if geracao and anterior and (
            not progresso or (anterior["total"], anterior["primeiro"])
            != (progresso["total"], progresso["primeiro"])
        ):
            invalidada, geracao = geracao, None
            item.pop("geracao", None)
        if not ok:
            meta["tentativas"] += 1
            if noturno and not aguarda_incremental(meta):''',
    )
    trocar(
        '            progresso_persistido = {**(progresso or {}), chave_fila: meta}',
        '''            if geracao:
                meta["geracao"] = geracao
            if invalidada:
                meta.pop("geracao", None)
                meta["geracao_invalidada"] = invalidada
            progresso_persistido = {**(progresso or {}), chave_fila: meta}''',
    )
    trocar(
        '    return {"dias": resultado, "fila": fila, "estado": estado}',
        '    return {"dias": resultado, "fila": fila, "estado": estado, "corte": agora.isoformat()}',
    )
    # A trava e a consulta ao recibo iniciam a transação antes do corte.
    # A versão persistida precisa registrar a hora efetiva da gravação.
    trocar(
        'insert into janelas values(%s,%s,%s,now()) on conflict(dia) do update set\n'
        '            progresso=excluded.progresso,fechado=excluded.fechado,atualizado=now()',
        'insert into janelas values(%s,%s,%s,clock_timestamp()) on conflict(dia) do update set\n'
        '            progresso=excluded.progresso,fechado=excluded.fechado,atualizado=excluded.atualizado',
    )
    # A consulta já ordena por última tentativa e dia. A ordenação estável
    # reserva as vagas do Incremental aos envios ainda não consumidos.
    trocar(
        "antigas.sort(key=lambda dia: (dia != ontem, not aguarda_incremental(metadados(dia))))",
        "antigas.sort(key=lambda dia: not aguarda_incremental(metadados(dia)))",
    )
    trocar(
        'minutos = 0 if noturno else min(120, 15 * 2 ** min(meta["tentativas"] - 1, 3))',
        'minutos = 0 if noturno or not motivos else min(120, 15 * 2 ** min(meta["tentativas"] - 1, 3))',
    )
    compile(codigo, "executor_pet_candidato.py", "exec")
    return codigo


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origem", type=Path)
    parser.add_argument("destino", type=Path)
    args = parser.parse_args()
    codigo = portar(args.origem.read_bytes())
    with args.destino.open("x", encoding="utf-8") as saida:
        saida.write(codigo)


if __name__ == "__main__":
    main()
