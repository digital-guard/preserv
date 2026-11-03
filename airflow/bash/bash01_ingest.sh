#!/bin/bash
# bash01: ingestao pelo makefile oficial do pacote (equivale ao python01_ingest.py).
#   make me                          gera o makefile a partir do make_conf.yaml
#   make <layer> ...                 cada layer pedido (ou todos: alvo all_layers)
#   make join-<layer> / all_joins    joins do layer com o cadastro
# uso: PG_DB=ingest21 bash01_ingest.sh <escopo> [layer,layer]
set -u
. "$(dirname "$0")/bash_comum.sh"
[ $# -ge 1 ] || uso
exige_banco "$@"
ESCOPO=$1; LAYERS=${2:-}
inicio_log
for p in $(pacotes "$ESCOPO"); do
    log_do_pacote "$p"; t0=$(date +%s)
    if ! gera_makefile "$p"; then
        registra "$p" ingest erro $(( $(date +%s) - t0 )) "make me falhou (ver $LOG_PACOTE)"; continue
    fi
    existentes=$(alvos "$p"); falhou=""; feitos=""
    for l in $(layers_do_pacote "$p" "$LAYERS"); do
        if ! echo "$existentes" | grep -qx "$l"; then continue; fi    # layer nao existe neste pacote
        if mk "$p" "$l"; then feitos="$feitos $l"; else falhou="$falhou $l"; fi
    done
    # joins: no makefile oficial NAO sao automaticos (alvo join-<layer> separado, all_joins). Aqui rodam depois
    # dos layers, como no python01: todos sem filtro; com filtro, join-<x> quando foi pedido <x> ou cad<x>
    # (reingerir qualquer um dos dois lados apaga o resultado do join anterior).
    for j in $(echo "$existentes" | grep '^join-'); do
        x=${j#join-}
        if [ -z "$LAYERS" ] || echo ",$LAYERS," | grep -qE ",(cad)?$x,"; then
            mk "$p" "$j" || falhou="$falhou $j"
        fi
    done
    dur=$(( $(date +%s) - t0 ))
    if [ -z "$feitos$falhou" ]; then registra "$p" ingest ok "$dur" "nenhum layer pedido neste pacote"
    elif [ -n "$falhou" ]; then registra "$p" ingest erro "$dur" "falhou:$falhou | ok:$feitos"
    else registra "$p" ingest ok "$dur" "layers:$feitos"; fi
done
fim_resumo
