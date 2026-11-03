#!/bin/bash
# Passo 5: bash01_ingest.sh (makefile oficial via script) no ingest21 recriado, comparado com o resultado do
# make direto do passo 3 (guardado em /dados/carlos/logs/validacao/<pacote>/mk_norm.txt e mk.txt).
# resumo em /dados/carlos/logs/validacao/resumo_bash.txt
AIR=/var/gits/_dg/preserv/airflow
cd $AIR
for P in "$@"; do
  REL=${P#preserv-}; PAIS=${REL%%/*}; R=${REL#*/data/}; R=${R%/_pk*}
  case "$R" in _pk*) ISO=$PAIS ;; *) ISO="$PAIS-${R//\//-}" ;; esac
  OUT=/dados/carlos/logs/validacao/$(echo "${PAIS}_${R}_${P##*/}" | tr '/' '_')
  t0=$(date +%s)
  PG_DB=ingest21 SANDBOX_ROOT=/dados/carlos/sandbox_mk LOGDIR=/dados/carlos/logs/bash bash bash/bash01_ingest.sh "$P" > "$OUT/bash01.out" 2>&1
  rc=$?
  psql postgres://postgres@localhost/ingest21 -v cidade="$ISO" -f sql/compara_norm.sql > "$OUT/bash_norm.txt" 2>&1
  psql postgres://postgres@localhost/ingest21 -v cidade="$ISO" -f sql/compara_ingestao.sql > "$OUT/bash.txt" 2>&1
  if diff <(cut -d'|' -f1,2,5 "$OUT/mk_norm.txt") <(cut -d'|' -f1,2,5 "$OUT/bash_norm.txt") > "$OUT/diff_bash.txt" \
     && diff <(grep -A99 '^layer_cadastral' "$OUT/mk.txt") <(grep -A99 '^layer_cadastral' "$OUT/bash.txt") >> "$OUT/diff_bash.txt"; then
     res="IGUAL ao make direto"
  else res="DIFERENTE do make direto"; fi
  { echo "== $P  bash01 rc=$rc $(( $(date +%s)-t0 )) s  $res"; grep -E "^\S.*\| (ok|erro) " "$OUT/bash01.out"; } >> /dados/carlos/logs/validacao/resumo_bash.txt
done
echo "FIM $(date)" >> /dados/carlos/logs/validacao/resumo_bash.txt
