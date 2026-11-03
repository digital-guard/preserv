#!/bin/bash
# roda valida_pacote.sh em sequencia; resumo em /dados/carlos/logs/validacao/resumo.txt
cd /var/gits/_dg/preserv/airflow
for p in "$@"; do
  bash sql/valida_pacote.sh "$p" 2>&1 | grep -E "^== |rc=|^IGUAL|^DIFERENTE" >> /dados/carlos/logs/validacao/resumo.txt
done
echo "FIM $(date)" >> /dados/carlos/logs/validacao/resumo.txt
