#!/bin/bash
# Publica o ingest21 (ingestao feita pelo makefile) com o mesmo CALL ingest.ppublicating_geojsons em
# /dados/carlos/cutgeo_test_mk e compara com a publicacao do ingest20 (python01) em /dados/carlos/cutgeo_test.
# resumo em /dados/carlos/logs/publicacao/resumo_mk.txt
cd /var/gits/_dg/preserv/airflow
for p in "$@"; do
  n=$(echo "$p" | tr '/' '_')
  REL=${p#preserv-}; PAIS=${REL%%/*}; SUB=${REL#*/}
  MK=/dados/carlos/cutgeo_test_mk/preservCutGeo-${PAIS}2021/$SUB
  PY=/dados/carlos/cutgeo_test/preservCutGeo-${PAIS}2021/$SUB
  t0=$(date +%s)
  python3 python02_publish.py /var/gits/_dg/$p --pg-db ingest21 --out-root /dados/carlos/cutgeo_test_mk --no-mail > /dados/carlos/logs/publicacao/mk_$n.log 2>&1
  rc=$?
  { echo "== $p  (publicacao ingest21=makefile x ingest20=python)  python02 rc=$rc $(( $(date +%s)-t0 )) s"
    python3 sql/compara_cutgeo.py "$MK" "$PY" | sed 's/arq_ofic/arq_mk  /; s/feic_ofic/feic_mk  /'
  } >> /dados/carlos/logs/publicacao/resumo_mk.txt 2>&1
done
echo "FIM $(date)" >> /dados/carlos/logs/publicacao/resumo_mk.txt
