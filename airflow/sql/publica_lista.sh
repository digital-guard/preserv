#!/bin/bash
# python02 --out-root /dados/carlos/cutgeo_test para cada pacote + compara_cutgeo.py com o CutGeo oficial
# resumo em /dados/carlos/logs/publicacao/resumo.txt
cd /var/gits/_dg/preserv/airflow
for p in "$@"; do
  n=$(echo "$p" | tr '/' '_')
  REL=${p#preserv-}; PAIS=${REL%%/*}; SUB=${REL#*/}
  OF=/var/gits/_dg/preservCutGeo-${PAIS}2021/$SUB
  TE=/dados/carlos/cutgeo_test/preservCutGeo-${PAIS}2021/$SUB
  t0=$(date +%s)
  python3 python02_publish.py /var/gits/_dg/$p --pg-db ingest20 --out-root /dados/carlos/cutgeo_test --no-mail > /dados/carlos/logs/publicacao/$n.log 2>&1
  rc=$?
  { echo "== $p  python02 rc=$rc $(( $(date +%s)-t0 )) s"
    grep -E "^- [a-z]+: " /dados/carlos/logs/publicacao/$n.log
    if [ -d "$OF" ]; then python3 sql/compara_cutgeo.py "$OF" "$TE"; else echo "sem CutGeo oficial em $OF"; fi
  } >> /dados/carlos/logs/publicacao/resumo.txt 2>&1
done
echo "FIM $(date)" >> /dados/carlos/logs/publicacao/resumo.txt
