#!/bin/bash
# bash04: limpeza pelo makefile oficial (equivale ao python04_clean.py).
#   make <layer>-clean ...   arquivos extraidos de cada layer pedido (ou alvo clean: todos)
#   make clean_sandbox       pasta do pacote em SANDBOX_ROOT (so sem filtro de layer)
# As tabelas brutas o proprio makefile ja apaga no fim de cada layer.
# uso: PG_DB=ingest21 bash04_clean.sh <escopo> [layer,layer]
set -u
. "$(dirname "$0")/bash_comum.sh"
[ $# -ge 1 ] || uso
exige_banco "$@"
ESCOPO=$1; LAYERS=${2:-}
inicio_log
for p in $(pacotes "$ESCOPO"); do
    log_do_pacote "$p"; t0=$(date +%s)
    [ -f "$p/makefile" ] || gera_makefile "$p" || { registra "$p" clean erro 0 "make me falhou"; continue; }
    if [ -n "$LAYERS" ]; then
        alvos_l=$(echo "$LAYERS" | tr ',' '\n' | sed 's/$/-clean/' | grep -xF -f - <(alvos "$p") | tr '\n' ' ')
        [ -n "$alvos_l" ] && mk "$p" $alvos_l; rc=$?
    else
        mk "$p" clean && mk "$p" clean_sandbox; rc=$?
    fi
    [ $rc = 0 ] && registra "$p" clean ok $(( $(date +%s) - t0 )) "" || registra "$p" clean erro $(( $(date +%s) - t0 )) "ver $LOG_PACOTE"
done
fim_resumo
