#!/bin/bash
# bash02: publicacao pelo makefile oficial (equivale ao python02_publish.py).
#   make publicating_geojsons_<layer>   para cada layer pedido (ou todos: alvo all_publications)
# Destino: o do makefile (CutGeo oficial, /var/gits/_dg/preservCutGeo-<PAIS>2021/...).
# Para teste, OUT_ROOT=/dados/carlos/cutgeo_test troca a raiz /var/gits/_dg pela pasta de teste.
# uso: PG_DB=ingest21 [OUT_ROOT=/dados/carlos/cutgeo_test] bash02_publish.sh <escopo> [layer,layer]
set -u
. "$(dirname "$0")/bash_comum.sh"
[ $# -ge 1 ] || uso
exige_banco "$@"
ESCOPO=$1; LAYERS=${2:-}; OUT_ROOT=${OUT_ROOT:-}
inicio_log
for p in $(pacotes "$ESCOPO"); do
    log_do_pacote "$p"; t0=$(date +%s)
    [ -f "$p/makefile" ] || gera_makefile "$p" || { registra "$p" publish erro 0 "make me falhou"; continue; }
    pubs=$(sed -n 's/^all_publications: *//p' "$p/makefile" | tr ' ' '\n' | grep -v '^$')
    falhou=""; feitos=""
    for alvo in $pubs; do
        l=${alvo#publicating_geojsons_}
        if [ -n "$LAYERS" ] && ! echo ",$LAYERS," | grep -q ",$l,"; then continue; fi
        if [ -n "$OUT_ROOT" ]; then
            oficial=$(sed -n "s/^$alvo: folder *= *//p" "$p/makefile")
            if mk "$p" "$alvo" folder="$OUT_ROOT/${oficial#$GITS/}"; then feitos="$feitos $l"; else falhou="$falhou $l"; fi
        else
            if mk "$p" "$alvo"; then feitos="$feitos $l"; else falhou="$falhou $l"; fi
        fi
    done
    dur=$(( $(date +%s) - t0 ))
    if [ -z "$feitos$falhou" ]; then registra "$p" publish ok "$dur" "nenhum layer publicavel pedido"
    elif [ -n "$falhou" ]; then registra "$p" publish erro "$dur" "falhou:$falhou | ok:$feitos"
    else registra "$p" publish ok "$dur" "layers:$feitos${OUT_ROOT:+ (teste em $OUT_ROOT)}"; fi
done
fim_resumo
