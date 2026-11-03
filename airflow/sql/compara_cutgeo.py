#!/usr/bin/env python3
"""Compara a publicacao de teste (python02 --out-root) com o CutGeo oficial, layer a layer.

uso: python3 sql/compara_cutgeo.py <pasta oficial do pacote> <pasta de teste do pacote>
  ex.: python3 sql/compara_cutgeo.py /var/gits/_dg/preservCutGeo-BR2021/data/RS/PortoAlegre/_pk0018.01 \
                                     /dados/carlos/cutgeo_test/preservCutGeo-BR2021/data/RS/PortoAlegre/_pk0018.01
Colunas: arquivos .geojson (sem geohashes.geojson) e feicoes de cada lado;
  prop_dif = feicoes cujas propriedades so existem de um lado, depois de normalizar: sem feature_id dentro de
             properties_agg (numeracao varia com row_number() OVER () sem ORDER BY), properties_agg ordenado,
             numeros arredondados em 6 casas;
  geom_dif = feicoes com as mesmas propriedades e geometria diferente.
Resultado: IGUAL (byte a byte nas feicoes), EQUIVALENTE (so numeracao/ordem), ou DIFERENTE com as contagens.
"""
import glob
import json
import os
import sys
from collections import Counter


def norm(v):
    if isinstance(v, float):
        return round(v, 6)
    if isinstance(v, list):
        return [norm(x) for x in v]
    if isinstance(v, dict):
        d = {k: norm(x) for k, x in v.items() if k != "feature_id"}
        if isinstance(d.get("properties_agg"), list):
            d["properties_agg"] = sorted(d["properties_agg"], key=lambda e: json.dumps(e, sort_keys=True))
        for k in ("geom_cmp_equals", "geom_cmp_frechet", "geom_cmp_intersec"):   # seguem a ordem de properties_agg
            if isinstance(d.get(k), list):
                d[k] = sorted(d[k], key=lambda e: json.dumps(e))
        return d
    return v


def layer_info(d):
    files = sorted(os.path.basename(f) for f in glob.glob(os.path.join(d, "*.geojson"))
                   if os.path.basename(f) != "geohashes.geojson")
    feats = []
    for f in files:
        try:
            feats += json.load(open(os.path.join(d, f), encoding="utf-8")).get("features") or []
        except Exception as e:
            print(f"  ERRO lendo {d}/{f}: {e}")
    return files, feats


def compare(fo, ft):
    raw_o = Counter(json.dumps([x.get("geometry"), x.get("properties")], sort_keys=True) for x in fo)
    raw_t = Counter(json.dumps([x.get("geometry"), x.get("properties")], sort_keys=True) for x in ft)
    if raw_o == raw_t:
        return "IGUAL", 0, 0
    po = Counter(json.dumps(norm(x.get("properties")), sort_keys=True) for x in fo)
    pt = Counter(json.dumps(norm(x.get("properties")), sort_keys=True) for x in ft)
    prop_dif = max(sum((po - pt).values()), sum((pt - po).values()))
    go = Counter(json.dumps([norm(x.get("properties")), x.get("geometry")], sort_keys=True) for x in fo)
    gt = Counter(json.dumps([norm(x.get("properties")), x.get("geometry")], sort_keys=True) for x in ft)
    geom_dif = max(sum((go - gt).values()), sum((gt - go).values())) - prop_dif
    if prop_dif == 0 and geom_dif == 0:
        return "EQUIVALENTE (so numeracao/ordem em properties_agg)", 0, 0
    return "DIFERENTE", prop_dif, geom_dif


def main(of, te):
    layers = sorted({os.path.basename(p) for p in glob.glob(os.path.join(of, "*")) + glob.glob(os.path.join(te, "*"))
                     if os.path.isdir(p)})
    print(f"{'layer':<12} {'arq_ofic':>8} {'arq_teste':>9} {'feic_ofic':>10} {'feic_teste':>10} {'prop_dif':>8} {'geom_dif':>8}  resultado")
    for l in layers:
        fo_files, fo = layer_info(os.path.join(of, l)) if os.path.isdir(os.path.join(of, l)) else ([], [])
        ft_files, ft = layer_info(os.path.join(te, l)) if os.path.isdir(os.path.join(te, l)) else ([], [])
        res, pd, gd = compare(fo, ft)
        if fo_files != ft_files:
            res += f" | arquivos: so oficial {len(set(fo_files) - set(ft_files))}, so teste {len(set(ft_files) - set(fo_files))}"
        print(f"{l:<12} {len(fo_files):>8} {len(ft_files):>9} {len(fo):>10} {len(ft):>10} {pd:>8} {gd:>8}  {res}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
