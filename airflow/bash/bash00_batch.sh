#!/bin/bash
# bash00: lote (equivale ao python00_batch.py): roda os passos pedidos para o escopo, pacote a pacote
# pelos scripts bash01..bash04. Nunca aprova (bash03 sem APPROVE_ID).
#   PASSOS=1,2 (default)   1 ingestao, 2 publicacao, 3 fila do datalake, 4 limpeza
# uso: PG_DB=ingest21 [PASSOS=1,2,3,4] [OUT_ROOT=/dados/carlos/cutgeo_test] bash00_batch.sh <escopo> [layer,layer]
set -u
D=$(dirname "$0")
. "$D/bash_comum.sh"
[ $# -ge 1 ] || uso
exige_banco "$@"
ESCOPO=$1; LAYERS=${2:-}; PASSOS=${PASSOS:-1,2}
echo ",$PASSOS," | grep -q ",1," && bash "$D/bash01_ingest.sh"  "$ESCOPO" "$LAYERS"
echo ",$PASSOS," | grep -q ",2," && bash "$D/bash02_publish.sh" "$ESCOPO" "$LAYERS"
echo ",$PASSOS," | grep -q ",3," && APPROVE_ID= bash "$D/bash03_promote.sh" "$ESCOPO"
echo ",$PASSOS," | grep -q ",4," && bash "$D/bash04_clean.sh"   "$ESCOPO" "$LAYERS"
exit 0
