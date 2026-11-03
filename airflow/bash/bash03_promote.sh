#!/bin/bash
# bash03: leva a ingestao para a fila de aprovacao do datalake (equivale ao python03_promote.py).
#   cd preserv/src; make to_donated_packcomponent   copia ingest.donated_packcomponent de PG_DB INTEIRO
#                                                   para optim.donated_packcomponent_not_approved
#   REGENERATE=1: make readme me_reproducibility    em cada pacote do escopo (README.md, reproducibility.sh)
#   APPROVE_ID=<id>: make approved_donated_packcomponent id=<id>   (aprovacao: decisao humana, um id por vez)
# O alvo oficial nao filtra por pacote: o escopo so vale para REGENERATE.
# uso: PG_DB=ingest21 [REGENERATE=1] [APPROVE_ID=n] bash03_promote.sh <escopo>
set -u
. "$(dirname "$0")/bash_comum.sh"
[ $# -ge 1 ] || uso
exige_banco "$@"
ESCOPO=$1
inicio_log
LOG_PACOTE="$LOGDIR/bash03_promote_${CARIMBO}_fila.log"; t0=$(date +%s)
if ( cd "$GITS/preserv/src" && make to_donated_packcomponent pg_db="$PG_DB" pg_datalake="$PG_DATALAKE" < /dev/null ) >> "$LOG_PACOTE" 2>&1; then
    registra "$GITS/$PG_DB" fila ok $(( $(date +%s) - t0 )) "optim.donated_packcomponent_not_approved em $PG_DATALAKE"
else
    registra "$GITS/$PG_DB" fila erro $(( $(date +%s) - t0 )) "ver $LOG_PACOTE"
fi
if [ -n "${APPROVE_ID:-}" ]; then
    t0=$(date +%s)
    if ( cd "$GITS/preserv/src" && echo | make approved_donated_packcomponent id="$APPROVE_ID" pg_datalake="$PG_DATALAKE" ) >> "$LOG_PACOTE" 2>&1; then
        registra "$GITS/id=$APPROVE_ID" aprova ok $(( $(date +%s) - t0 )) ""
    else
        registra "$GITS/id=$APPROVE_ID" aprova erro $(( $(date +%s) - t0 )) "ver $LOG_PACOTE"
    fi
fi
if [ "${REGENERATE:-0}" = 1 ]; then
    for p in $(pacotes "$ESCOPO"); do
        log_do_pacote "$p"; t0=$(date +%s)
        [ -f "$p/makefile" ] || gera_makefile "$p"
        if mk "$p" readme && mk "$p" me_reproducibility; then
            registra "$p" readme ok $(( $(date +%s) - t0 )) "README.md e reproducibility.sh"
        else
            registra "$p" readme erro $(( $(date +%s) - t0 )) "ver $LOG_PACOTE"
        fi
    done
fi
fim_resumo
