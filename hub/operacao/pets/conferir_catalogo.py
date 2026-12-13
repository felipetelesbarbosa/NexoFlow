"""Seleciona criativos de autoria PET ou com linha PET comprovada para o ensaio."""
import argparse
import json
import re
import runpy
from pathlib import Path

from nexoflow_hub.delivery_channels import PET_PAGE, message_channels

regras = runpy.run_path(str(Path(__file__).resolve().parents[2] / "gerar-referencia-canais.py"))

def extrair(catalogo):
    indices = regras["classify_catalog"](catalogo, "PET")
    numeros = {re.sub(r"\D", "", linha["numero_normalizado"])
               for projeto in catalogo["telefones_weni"]["projetos"]
               if projeto["projeto"] == "Delivery Pets Líder" for linha in projeto["linhas"]}
    for campanha in catalogo["campanhas"]:
        grupos = {v["adset_id"]: v for v in campanha["conjuntos"]}
        for ad in campanha["anuncios"]:
            telefones = {re.sub(r"\D", "", str(n)) for n in ad.get("numeros_whatsapp_em_links") or []}
            if str(ad.get("pagina_id")) != PET_PAGE and not telefones.intersection(numeros):
                continue
            chave = ad["ad_id"]
            classe, conjunto, campanha_id = indices[chave]
            destino = grupos.get(conjunto, {}).get("tipo_destino") or ""
            yield {"anuncio": chave, "conjunto": conjunto, "campanha": campanha_id,
                   "destino_meta": destino, "canais_configurados": sorted(message_channels(destino)),
                   "classe": classe}

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("catalogo", type=Path)
    parser.add_argument("saida", type=Path)
    args = parser.parse_args()
    linhas = list(extrair(json.loads(args.catalogo.read_text())))
    args.saida.write_text(json.dumps(linhas, ensure_ascii=False))
