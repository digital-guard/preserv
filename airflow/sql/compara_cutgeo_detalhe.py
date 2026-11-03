#!/usr/bin/env python3
"""Detalhe de um layer: quantas feicoes tem propriedades diferentes e quantas so geometria diferente.
uso: python3 sql/compara_cutgeo_detalhe.py <pasta oficial do layer> <pasta de teste do layer>"""
import glob, json, os, sys
from collections import Counter

def feats(d):
    out = []
    for f in sorted(glob.glob(os.path.join(d, "*.geojson"))):
        if os.path.basename(f) == "geohashes.geojson":
            continue
        out += json.load(open(f, encoding="utf-8")).get("features") or []
    return out

def key(x):
    return json.dumps(x.get("properties"), sort_keys=True)

o, t = feats(sys.argv[1]), feats(sys.argv[2])
po, pt = Counter(key(x) for x in o), Counter(key(x) for x in t)
print("feicoes oficial/teste:", len(o), len(t))
print("propriedades so no oficial:", sum((po - pt).values()), " so no teste:", sum((pt - po).values()))
go = {(key(x), json.dumps(x.get("geometry"))) for x in o}
gt = {(key(x), json.dumps(x.get("geometry"))) for x in t}
print("pares (prop,geom) so oficial:", len(go - gt), " so teste:", len(gt - go))
for k in list(po - pt)[:2]:
    print(" ex. oficial:", k[:250])
for k in list(pt - po)[:2]:
    print(" ex. teste:  ", k[:250])
