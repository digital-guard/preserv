#!/bin/bash
# Validacao de um pacote: makefile oficial em ingest21, python01 em ingest20, compara_ingestao.sql nos dois + diff.
# uso: bash sql/valida_pacote.sh preserv-BR/data/RS/PortoAlegre/_pk0018.01 [isolabel]
# saida: /dados/carlos/logs/validacao/<pais>_<cidade>_<pk>/ (mk.log, py.log, mk.txt, py.txt, diff.txt)
P=$1
GITS=/var/gits/_dg
AIR=$GITS/preserv/airflow
REL=${P#preserv-}; PAIS=${REL%%/*}; R=${REL#*/data/}; R=${R%/_pk*}
case "$R" in _pk*) ISO_DEF=$PAIS ;; *) ISO_DEF="$PAIS-${R//\//-}" ;; esac
ISO=${2:-$ISO_DEF}
NOME=$(echo "${PAIS}_${R}_${P##*/}" | tr '/' '_')
OUT=/dados/carlos/logs/validacao/$NOME
mkdir -p "$OUT"
echo "== $P  isolabel=$ISO  saida=$OUT"
cd "$GITS/$P" || exit 1
t0=$(date +%s)
# makefile so quando o pacote ainda nao esta no ingest21 (rodar de novo duplica layers com p_check_file_id_exist=false)
JA=$(psql -At postgres://postgres@localhost/ingest21 -c "SELECT count(*) FROM ingest.vw03full_layer_file WHERE isolabel_ext='$ISO'" 2>/dev/null)
if [ "${JA:-0}" != "0" ] && [ -z "$FORCA_MK" ]; then
  echo "makefile: pacote ja esta no ingest21 ($JA componentes), nao roda de novo"
else
if [ ! -s makefile ] || ! grep -q "^me:" makefile 2>/dev/null; then
  sudo chmod 777 makefile 2>/dev/null   # pacote sem makefile (preserv-CL, preserv-AR): mesmo comando do alvo "me"
  PK=$(grep 'pack_id' < make_conf.yaml | cut -f2 -d':' | sed 's/^[ \t]*//' | sed 's/[\ \#].*//')
  (cd $GITS/preserv/src && make generate_makefile country=$PAIS pack_id=$PK baseSrcPack="$GITS/$P" baseSrc=$GITS output="$GITS/$P/makefile") > "$OUT/mk_bootstrap.log" 2>&1
  echo "makefile gerado (bootstrap) rc=$?"
  sudo chmod 777 "$GITS/$P/makefile"   # como o alvo me: sudo chmod 777 $(tmpfile)
fi
{ TERM=xterm make me pg_db=ingest21 sandbox_root=/dados/carlos/sandbox_mk nointeraction=y < /dev/null
  J=""; grep -q '^all_joins:' makefile && J=all_joins
  TERM=xterm make all_layers $J pg_db=ingest21 sandbox_root=/dados/carlos/sandbox_mk nointeraction=y < /dev/null; } > "$OUT/mk.log" 2>&1
echo "makefile rc=$? $(( $(date +%s)-t0 )) s"
fi
t0=$(date +%s)
cd "$AIR" && DG_SANDBOX_ROOT=/dados/carlos/sandbox python3 python01_ingest.py "$GITS/$P" --pg-db ingest20 --no-mail > "$OUT/py.log" 2>&1
echo "python01 rc=$? $(( $(date +%s)-t0 )) s"
psql postgres://postgres@localhost/ingest21 -v cidade="$ISO" -f "$AIR/sql/compara_ingestao.sql" > "$OUT/mk.txt" 2>&1
psql postgres://postgres@localhost/ingest20 -v cidade="$ISO" -f "$AIR/sql/compara_ingestao.sql" > "$OUT/py.txt" 2>&1
psql postgres://postgres@localhost/ingest21 -v cidade="$ISO" -f "$AIR/sql/compara_norm.sql" > "$OUT/mk_norm.txt" 2>&1
psql postgres://postgres@localhost/ingest20 -v cidade="$ISO" -f "$AIR/sql/compara_norm.sql" > "$OUT/py_norm.txt" 2>&1
if diff "$OUT/mk.txt" "$OUT/py.txt" > "$OUT/diff.txt"; then echo "IGUAL"
elif diff "$OUT/mk_norm.txt" "$OUT/py_norm.txt" > /dev/null && diff <(grep -A99 '^layer_cadastral' "$OUT/mk.txt") <(grep -A99 '^layer_cadastral' "$OUT/py.txt") > /dev/null; then echo "IGUAL (normalizado: so a ordem de properties_agg muda)"
elif diff <(cut -d'|' -f1,2,5 "$OUT/mk_norm.txt") <(cut -d'|' -f1,2,5 "$OUT/py_norm.txt") > /dev/null && diff <(grep -A99 '^layer_cadastral' "$OUT/mk.txt") <(grep -A99 '^layer_cadastral' "$OUT/py.txt") > /dev/null; then echo "IGUAL no conteudo (so a numeracao feature_id muda)"
else echo "DIFERENTE"; diff "$OUT/mk_norm.txt" "$OUT/py_norm.txt"; fi
echo "-- makefile:"; cat "$OUT/mk.txt"
