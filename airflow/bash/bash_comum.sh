#!/bin/bash
# Funcoes comuns dos scripts bash00..bash04: mesmas funcoes dos python00..04, mas executando os
# makefiles oficiais de cada pacote (gerados por "make me" a partir dos templates de preserv/src).
#
# Primeiro parametro (escopo), sempre relativo a /var/gits/_dg ou caminho absoluto:
#   all                                   todos os pacotes de todos os paises
#   preserv-BR                            um pais inteiro
#   preserv-BR/data/RS                    um estado (todas as cidades)
#   preserv-BR/data/RS/PortoAlegre        uma cidade (todos os pacotes dela)
#   preserv-BR/data/RS/PortoAlegre/_pk0018.01   um pacote
# Segundo parametro (opcional): layer ou lista de layers separada por virgula, ex. via ou via,nsvia
#
# Variaveis de ambiente:
#   PG_DB          banco de ingestao (obrigatorio), ex. ingest21
#   PG_DATALAKE    datalake (default dl05s_main)
#   SANDBOX_ROOT   onde os arquivos sao extraidos (default /dados/carlos/sandbox; /tmp e tmpfs de 12 GB)
#   LOGDIR         logs por pacote (default /dados/carlos/logs/bash)

GITS=/var/gits/_dg
PG_DATALAKE=${PG_DATALAKE:-dl05s_main}
SANDBOX_ROOT=${SANDBOX_ROOT:-/dados/carlos/sandbox}
LOGDIR=${LOGDIR:-/dados/carlos/logs/bash}
export TERM=xterm                   # os makefiles usam tput (bold/sgr0); com TERM=dumb (ssh sem tty) o tput falha e para o alvo

uso() {
    sed -n '2,20p' "$(dirname "$0")/bash_comum.sh" | sed 's/^# \{0,1\}//'
    echo "uso: $(basename "$0") <escopo> [layer,layer]"
    exit 2
}

exige_banco() {
    [ -n "${PG_DB:-}" ] || { echo "ERRO: defina PG_DB, ex.: PG_DB=ingest21 $(basename "$0") $*"; exit 2; }
}

# Lista as pastas de pacote (_pkNNNN.NN com make_conf.yaml) dentro do escopo, em ordem.
pacotes() {
    local escopo=$1 base
    if [ "$escopo" = all ]; then
        base="$GITS"
    elif [ "${escopo:0:1}" = / ]; then
        base="$escopo"
    else
        base="$GITS/$escopo"
    fi
    [ -d "$base" ] || { echo "ERRO: pasta nao existe: $base" >&2; return 1; }
    find "$base" -path "*/preserv-*/data/*" -name make_conf.yaml 2>/dev/null \
        | sed 's#/make_conf.yaml$##' \
        | grep -E '/_pk[0-9]{4}\.[0-9]{2}$' \
        | sort
}

# Executa um alvo do makefile do pacote, sem perguntas, gravando no log do pacote.
mk() {
    local pasta=$1; shift
    ( cd "$pasta" && make "$@" pg_db="$PG_DB" sandbox_root="$SANDBOX_ROOT" nointeraction=y < /dev/null ) >> "$LOG_PACOTE" 2>&1
}

# Alvos que existem no makefile do pacote (para filtrar layers, joins e publicacoes).
alvos() {
    grep -oE '^[a-zA-Z0-9_-]+:' "$1/makefile" | tr -d ':' | sort -u
}

# Gera o makefile do pacote a partir do yaml (make me).
# Pacote ainda sem makefile (ex. preserv-CL, preserv-AR: makefile esta no .gitignore e nunca foi gerado):
# "make me" nao tem de onde partir; gera o primeiro com o mesmo comando do alvo me
# (preserv/src: make generate_makefile ...) e o mesmo "sudo chmod 777" (o arquivo e gravado pelo servidor Postgres).
gera_makefile() {
    local pasta=$1 pais pk
    if [ ! -r "$pasta/makefile" ] || ! grep -q '^me:' "$pasta/makefile" 2>/dev/null; then
        sudo chmod 777 "$pasta/makefile" 2>/dev/null
        if ! grep -q '^me:' "$pasta/makefile" 2>/dev/null; then
            pais=$(echo "$pasta" | sed -E 's#.*/preserv-([A-Z]+)/.*#\1#')
            pk=$(grep 'pack_id' < "$pasta/make_conf.yaml" | cut -f2 -d':' | sed 's/^[ \t]*//' | sed 's/[\ \#].*//')
            echo "-- pacote sem makefile: gerando o primeiro (country=$pais pack_id=$pk) --" >> "$LOG_PACOTE"
            ( cd "$GITS/preserv/src" && make generate_makefile country="$pais" pack_id="$pk" baseSrcPack="$pasta" \
                  baseSrc="$GITS" output="$pasta/makefile" ) >> "$LOG_PACOTE" 2>&1 || return 1
            sudo chmod 777 "$pasta/makefile"
        fi
    fi
    mk "$pasta" me
}

# Layers pedidos no 2o parametro; vazio = todos os do all_layers do makefile.
layers_do_pacote() {
    local pasta=$1 pedido=$2
    if [ -n "$pedido" ]; then
        echo "$pedido" | tr ',' '\n' | grep -v '^$'
    else
        sed -n 's/^all_layers: *//p' "$pasta/makefile" | tr ' ' '\n' | grep -v '^$'
    fi
}

inicio_log() {
    mkdir -p "$LOGDIR"
    CARIMBO=$(date -u +%Y%m%dT%H%M%SZ)
    RESUMO="$LOGDIR/$(basename "$0" .sh)_$CARIMBO.resumo.txt"
    : > "$RESUMO"
}

log_do_pacote() {
    local rel=${1#$GITS/}
    LOG_PACOTE="$LOGDIR/$(basename "$0" .sh)_${CARIMBO}_$(echo "$rel" | tr '/' '_').log"
    : > "$LOG_PACOTE"
}

registra() {   # registra <pacote> <passo> <rc> <segundos> <detalhe>
    printf '%-55s | %-8s | %-4s | %6s s | %s\n' "${1#$GITS/}" "$2" "$3" "$4" "$5" | tee -a "$RESUMO"
}

fim_resumo() {
    local n ok
    n=$(wc -l < "$RESUMO"); ok=$(grep -c '| ok ' "$RESUMO")
    echo "--- $ok ok de $n | resumo: $RESUMO | logs: $LOGDIR/$(basename "$0" .sh)_${CARIMBO}_*.log"
}
