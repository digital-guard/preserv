#!/usr/bin/env python3
"""
python01_ingest: make_conf.yaml -> ingestao no banco de ingestao (ex. ingest20).

Substitui o makefile gerado por mustache. A interpretacao do yaml (codec -> srid,
charset, delimiter, extensao; orig_tabname; tabname; layername; joins) vem da mesma
funcao que alimenta os templates, optim.jsonb_mustache_prepare no datalake, para
que este script e o makefile nunca divirjam. Para cada layer:

  1. garante o arquivo original em DG_ORIG (baixa de dl.digital-guard.org se faltar);
  2. extrai com 7z (ou copia, se `uncompacted`) para /tmp/sandbox/_pk<pack_id>_<pkversion>;
  3. carrega a tabela bruta, espelhando o template common003_shp2pgsql.mustache:
       shp2sql            ogr2ogr com convencao shp2pgsql (gid, geom, MULTI*), CRS nativo
       shp2sqlparalell    idem, todos os .shp acumulados numa tabela, um any_load
       gdb2sql / ogr2ogr  ogr2ogr <fonte> <orig_tabname> -lco GEOMETRY_NAME=geom -a_srs EPSG:<srid>
       geojson2sql        SQL: geojson_readfile_features_jgeom (jgeom/properties), com split se > 150 MB
       csv2sql            xlsx2csv / iconv+dos2unix se preciso, depois ingest.fdw_generate_direct_csv
       txt2sql            ingest.copy_tabular_data
       osm2sql            NAO suportado aqui (fluxo OpenStreetMap: osm2pgsql + ingest.osm_load)
  4. aplica sql_view (se houver) e chama ingest.any_load() (ou any_load_loop com partition_by),
     que valida geometrias, deduplica e grava ingest.donated_packcomponent (lineage);
  5. joins: ingest.join() para cada par da chave 'joins' do dicionario preparado
     (equivale ao all_joins do makefile; --no-join desliga);
  6. relatorio a partir de ingest.vw06ingest_report, por e-mail.

CRS: nunca reprojeta. sql_view roda no CRS nativo (st_area/st_length em metros) e o
any_load converte para 4326. srid_proj do yaml vai em -a_srs como string proj, sem
inserir SRID aleatorio em spatial_ref_sys.

Idempotente: antes de carregar, remove o componente anterior do mesmo
(packvers_id, ftid) e suas features (--no-reset desliga).

Ciclo do analista (dado novo que da erro):
  * a tabela bruta pk<packvers>_p<N>_<layer>, a view tecnica vw<N>_pk..._<layer>
    (= sql_view do yaml) e a view legivel vw_<isolabel>_<layer> ficam no banco
    apos a execucao e sao recriadas a cada rodada (--drop-tables limpa no fim);
  * --stage load carrega e cria as views sem chamar any_load, para testar o
    sql_view no psql/QGIS; depois corrige make_conf.yaml e roda de novo;
  * --layer via reexecuta so um layer (e so os joins em que ele participa);
    o sandbox e mantido (--clean-sandbox apaga).

Uso:
  python01_ingest.py /var/gits/_dg/preserv-BR/data/RS/PortoAlegre/_pk0018.01 --pg-db ingest20
  python01_ingest.py <pasta> --pg-db ingest20 --layer via --stage load
"""
import argparse
import glob
import os
import subprocess
import re
import shlex
import shutil
import sys
from datetime import datetime, timezone
import time
import socket
from pathlib import Path

import dg_common as dg

LOG = dg.LOG

OGR_SHP = {"shp2sql", "shp2sqlparalell"}
OGR_OTHER = {"gdb2sql", "ogr2ogr"}
SQL_TABULAR = {"csv2sql", "txt2sql"}
SUPPORTED = OGR_SHP | OGR_OTHER | SQL_TABULAR | {"geojson2sql"}
GEOJSON_SPLIT_BYTES = 157286400  # 150 MB, como no template
METHOD_EXT = {"shp2sql": "shp", "shp2sqlparalell": "shp", "gdb2sql": "gdb", "geojson2sql": "geojson",
              "csv2sql": "csv", "txt2sql": "txt"}  # fallback quando o gerador nao devolveu 'extension'
JUNK_RE = re.compile(r"(^|/)(\._[^/]*|__MACOSX(/.*)?|\.DS_Store|Thumbs\.db)$")


# ----------------------------------------------------------------- helpers
def is_junk(path):
    """Lixo de empacotamento (AppleDouble ._x.shp, __MACOSX, .DS_Store) que casa com *nome*.ext."""
    return bool(JUNK_RE.search(path))


def ensure_orig_file(fname, dry_run):
    path = Path(dg.CFG["orig"]) / fname
    if path.exists():
        return path
    LOG.warning("arquivo %s nao existe em %s; baixando", fname, dg.CFG["orig"])
    dg.run(["wget", "-q", "-P", dg.CFG["orig"], f"{dg.CFG['dl_url']}/{fname}"], dry_run=dry_run)
    dg.run(["sudo", "chown", "postgres:www-data", str(path)], dry_run=dry_run, check=False)
    return path


def names_of(item):
    """orig_filename(s) a procurar: orig_subfilename > orig_filename_array > orig_filename."""
    lconf, prep = item["conf"], item["prep"]
    n = lconf.get("orig_subfilename") or prep.get("orig_filename_array") or lconf.get("orig_filename")
    n = n if isinstance(n, list) else [n]
    return [str(x) for x in n if x]


def filename_with_ext(item, name=None):
    """Nome do arquivo no sandbox como o template monta: orig_filename[.extension]."""
    lconf, prep = item["conf"], item["prep"]
    name = name or str(lconf.get("orig_filename"))
    if prep.get("orig_filename_with_extension") or lconf.get("orig_filename_with_extension"):
        return name
    if prep.get("isXlsx"):
        return f"{name}.xlsx"
    ext = lconf.get("orig_ext") or prep.get("extension") or METHOD_EXT.get(item["method"], "")
    return f"{name}.{ext.lstrip('.')}" if ext else name


def charset_is_utf8(prep):
    cs = (prep.get("charset") or "UTF-8").upper().replace("-", "")
    return prep.get("isUtf8", cs in ("UTF8", "USASCII", "ASCII"))


def srs_args(pkg, item):
    """-a_srs: srid_proj (string proj) ou EPSG:<srid> resolvido pelo gerador (codec). Nunca -t_srs."""
    srid = item["prep"].get("srid") or pkg.conf.get("srid")
    try:
        n = int(str(srid))
    except (TypeError, ValueError):
        n = None
    if n and n < 900000:                       # codec do layer (ex. 'SHP~Latin1;srid=31984') vence o srid_proj do pacote
        return ["-a_srs", f"EPSG:{n}"]
    if pkg.srid_proj:
        return ["-a_srs", str(pkg.srid_proj)]
    if n:
        return ["-a_srs", f"EPSG:{n}"]
    return []


ARCHIVE_EXT = (".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".tar.gz")


def make_vars(pkg, item):
    """Variaveis do makefile usadas nos yamls: $(tabname), $(srid), $(sandbox); '$$' do make e '$'."""
    srid = item["prep"].get("srid") or pkg.conf.get("srid") or ""
    return {"tabname": item["tabname"], "srid": str(srid), "sandbox": str(pkg.sandbox)}


def subst_make(text, mvars):
    """Expande o texto como o make faria no makefile gerado (o yaml e escrito para ele, nao se altera o yaml):
    $$ -> $ ; $(nome) -> variavel ; $x (um caractere, ex. $' em PuertoMontt) -> variavel inexistente = vazio."""
    def rep(m):
        tok = m.group(0)
        if tok == "$$":
            return "$"
        if tok.startswith("$(") or tok.startswith("${"):
            return mvars.get(tok[2:-1], "")
        return ""                      # $' $c ... : variavel de um caractere, vazia no make
    return re.sub(r"\$\$|\$\([^)]*\)|\$\{[^}]*\}|\$.", rep, text)


def ogr_pg():
    return f"PG:dbname={dg.CFG['pg_db']} " + dg.pg_conn_kv()


# ------------------------------------------------------------ extracao
def extract(pkg, item, dry_run):
    lconf, prep, fconf = item["conf"], item["prep"], item["file"]
    sb = pkg.sandbox
    if not dry_run:
        sb.mkdir(parents=True, exist_ok=True)
        os.chmod(sb, 0o777)
    src = ensure_orig_file(fconf["file"], dry_run)
    if fconf.get("uncompacted") or (prep.get("file_data") or {}).get("uncompacted"):
        target = sb / filename_with_ext(item)
        LOG.info("copiando arquivo nao compactado -> %s", target)
        if not dry_run:
            shutil.copy(src, target)
    else:
        extract_str = prep.get("orig_filename_string_extract") or lconf.get("orig_filename_string_extract")
        if extract_str:
            patterns = shlex.split(str(extract_str))          # ja vem no formato de linha de comando
        else:
            patterns = [f"*{n}*" for n in (prep.get("orig_filename_array") or [lconf.get("orig_filename")]) if n] or ["*"]
        opts = str(lconf.get("7z_opts") or "").split()
        # -r: o filtro tambem vale dentro de subpastas do arquivo (CL: R01/MANZANA_*.shp; CO: shp/U_NOMENCLATURA_*.shp)
        dg.run(["7z", *opts, "x", "-y", "-r", str(src), *patterns], cwd=str(sb), dry_run=dry_run)
    if lconf.get("orig_subfilename") and not dry_run:
        # orig_filename e um arquivo compactado dentro do arquivo original: extrai-lo tambem
        base = str(lconf.get("orig_filename") or "")
        sub = str(lconf["orig_subfilename"])
        inner = [f for f in glob.glob(str(sb / "**" / f"*{base}*"), recursive=True)
                 if f.lower().endswith(ARCHIVE_EXT) and os.path.isfile(f)]
        # o 7z so entende * e ?; classes como [0-9][0-9]_[A-Z][A-Z] (_pk0001.05) sao resolvidas depois pelo glob
        inner_filter = [] if "[" in sub else [f"*{sub}*"]
        for f in inner:
            dg.run(["7z", "x", "-y", "-r", f, *inner_filter], cwd=str(sb), dry_run=dry_run)
    dg.run(f"chmod -R a+rwx {dg.sh_quote(str(sb))} 2>/dev/null || true", dry_run=dry_run, check=False)
    if lconf.get("after_extract"):
        ae = lconf["after_extract"]
        for c in (ae if isinstance(ae, list) else [ae]):
            dg.run(subst_make(str(c), make_vars(pkg, item)), cwd=str(sb), dry_run=dry_run)


def find_sources(pkg, item, dry_run):
    """Arquivos de entrada do layer no sandbox.
    shp (e csv multiplo): find "*nome*.ext" como o makefile, ignorando lixo;
    gdb: diretorio *nome*; demais: caminho exato <sandbox>/<nome>[.ext] com fallback por glob."""
    method, lconf = item["method"], item["conf"]
    ext = (lconf.get("orig_ext") or item["prep"].get("extension") or METHOD_EXT.get(method, "")).lstrip(".")
    found = []
    for n in names_of(item):
        exact = pkg.sandbox / filename_with_ext(item, n)
        if method in OGR_SHP or lconf.get("orig_subfilename") or item["prep"].get("multiple_files"):
            pat = f"**/*{n}" if n.lower().endswith(f".{ext}") else f"**/*{n}*.{ext}"
            # mesma busca e MESMA ORDEM do template: find $(sandbox) -path "*<nome>*.<ext>" (a ordem define a numeracao
            # quando varios arquivos vao para o mesmo layer, e o primeiro da o nome do componente: head -n 1)
            fpat = f"*{n}" if n.lower().endswith(f".{ext}") else f"*{n}*.{ext}"
            out = subprocess.run(["find", str(pkg.sandbox), "-path", fpat], capture_output=True, text=True).stdout \
                if pkg.sandbox.exists() else ""
            hits = list(dict.fromkeys(h for h in out.splitlines() if h and not is_junk(h)))
        else:
            pat = f"**/{exact.name}" if not (exact.name.endswith(f".{ext}") and n.lower().endswith(f".{ext}")) else f"**/*{n}"
            hits = sorted({h for h in glob.glob(str(pkg.sandbox / pat), recursive=True) if not is_junk(h)})
        if exact.exists() and str(exact) in hits:
            hits = [str(exact)]
        hits = [h for h in hits if (os.path.isdir(h) if method == "gdb2sql" else os.path.isfile(h))]
        if not hits and dry_run:
            hits = [str(exact)]
        if not hits:
            raise FileNotFoundError(f"layer {item['name']}: nenhum '{pat}' em {pkg.sandbox}")
        if len(hits) > 1 and method != "shp2sqlparalell":
            LOG.warning("layer %s: %d arquivos casam com %s; carregados em sequencia: %s",
                        item["name"], len(hits), pat, [os.path.basename(h) for h in hits])
        found.extend(hits)
    return found


# ------------------------------------------------------------ carregadores
def drop_table(conn, item, dry):
    kind = "FOREIGN TABLE" if item["method"] == "csv2sql" else "TABLE"
    dg.sql(conn, f"DROP {kind} IF EXISTS {item['tabname']} CASCADE", fetch=False, dry_run=dry)


def shp_summary(src):
    """Saida de 'ogrinfo -so' do shapefile ('' se nao for possivel ler)."""
    try:
        return subprocess.run(["ogrinfo", "-so", "-al", "-geom=NO", src], capture_output=True, text=True,
                              errors="replace", timeout=120).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def shp_geomtype(src, summary=None):
    """Tipo de geometria do shapefile (linha 'Geometry:' do ogrinfo); '' se nao for possivel ler."""
    out = shp_summary(src) if summary is None else summary
    m = re.search(r"^Geometry:\s*(.+)$", out, re.M)
    return (m.group(1).strip() if m else "")


def shp_fields(src, summary=None):
    """Nomes (minusculos) dos campos do DBF, como ficam apos LAUNDER."""
    out = shp_summary(src) if summary is None else summary
    return [m.group(1).lower() for m in re.finditer(r"^(\w+): (?:Integer|Integer64|Real|String|Date|Time|DateTime|Binary)\b", out, re.M)]


def fix_fid_column(conn, tab, dry):
    """Shapefile com campo proprio 'gid' (Joinville, Jundiai): a carga usou FID=ogc_fid; como o shp2pgsql,
    o campo original vira __gid e a chave sequencial passa a se chamar gid."""
    if dry:
        return
    cols = [r["column_name"] for r in dg.sql(conn, "SELECT column_name FROM information_schema.columns "
                                                   "WHERE table_name=%s", (tab,)) or []]
    if "ogc_fid" not in cols:
        return
    if "gid" in cols:
        LOG.info("%s: campo 'gid' do shapefile renomeado para __gid (como shp2pgsql)", tab)
        dg.sql(conn, f"ALTER TABLE {tab} RENAME COLUMN gid TO __gid", fetch=False)
    dg.sql(conn, f"ALTER TABLE {tab} RENAME COLUMN ogc_fid TO gid", fetch=False)


def load_shp(pkg, item, src, dry, append=False):
    """shp2pgsql -D [-W charset] -s srid: ogr2ogr com gid, geom, CRS nativo.

    Equivalencias com shp2pgsql: PRECISION=NO -> DBF 'N 19.11' vira float8 e nao NUMERIC(19,11)
    (que estoura com 'numeric field overflow'); PROMOTE_TO_MULTI so para linhas/poligonos,
    pois shp2pgsql mantem POINT e o any_load de geoaddress rejeita MULTIPOINT.
    """
    summary = shp_summary(src) if (not dry and os.path.exists(src)) else ""
    # campo 'gid' no DBF (Joinville: duplicado; Jundiai: Real) colide com FID=gid ('Wrong field type for gid',
    # 'duplicate key'): carrega com FID=ogc_fid e fix_fid_column() renomeia depois, como faz o shp2pgsql (__gid)
    fid = "ogc_fid" if "gid" in shp_fields(src, summary) else "gid"
    if fid != "gid":
        LOG.info("shapefile tem campo proprio 'gid': chave sequencial carregada como ogc_fid")
    cmd = ["ogr2ogr", "-f", "PostgreSQL", ogr_pg(), src, "-nln", item["tabname"],
           "-append" if append else "-overwrite",
           "-lco", "GEOMETRY_NAME=geom", "-lco", f"FID={fid}", "-lco", "LAUNDER=YES", "-lco", "SPATIAL_INDEX=NONE",
           "-lco", "PRECISION=NO", "--config", "PG_USE_COPY", "YES",
           # aneis como o shp2pgsql (validado em 2026-11-03: Rio Branco quadras byte a byte igual com DEFAULT;
           # sem a opcao o driver shapefile do GDAL 3.13 gerou 69 "Nested shells")
           "--config", "OGR_ORGANIZE_POLYGONS", "DEFAULT"]
    # sem -skipfailures: ele forca uma transacao por feicao e deixa a carga ~130x mais lenta
    # (Manaus, 577 mil poligonos: 252 s contra 1,9 s). Erros de geometria param o layer, como no shp2pgsql.
    gtype = shp_geomtype(src, summary)
    if "point" in gtype.lower():
        if "multi" in gtype.lower():
            # shapefile tipo MultiPoint com um ponto por feicao: any_load so aceita POINT em geoaddress/geopoint
            LOG.info("shapefile Multi Point (%s): explodindo em POINT", gtype)
            cmd += ["-explodecollections", "-nlt", "POINT"]   # MultiPoint de 1 ponto vira POINT (gid renumerado)
        else:
            LOG.info("shapefile de pontos (%s): sem PROMOTE_TO_MULTI", gtype)
    else:
        cmd += ["-nlt", "PROMOTE_TO_MULTI"]
    cmd += srs_args(pkg, item)
    cs = item["prep"].get("charset") or item["conf"].get("charset")
    if cs:
        cmd += ["--config", "SHAPE_ENCODING", str(cs)]
    if item["conf"].get("method_opts") and item["method"] in OGR_SHP:
        pass  # method_opts de shp2pgsql (ex. -S) nao tem equivalente direto; MULTI ja e o padrao
    dg.run(cmd, dry_run=dry)


def load_ogr(pkg, item, src, dry):
    """Template isGdb/isOgr: ogr2ogr -lco GEOMETRY_NAME=geom -overwrite <fonte> [orig_tabname] -nln tab -a_srs EPSG:srid method_opts."""
    cmd = ["ogr2ogr", "-lco", "GEOMETRY_NAME=geom", "-overwrite", "-f", "PostgreSQL", ogr_pg(), src]
    tabname_in = item["prep"].get("orig_tabname") or item["conf"].get("orig_tabname")
    if tabname_in:
        cmd.append(str(tabname_in))
    cmd += ["-nln", item["tabname"]] + srs_args(pkg, item)
    if item["conf"].get("method_opts"):
        cmd += str(item["conf"]["method_opts"]).split()
    dg.run(cmd, dry_run=dry)


def load_geojson(conn, pkg, item, src, dry):
    """Template isGeojson: tabela via geojson_readfile_features_jgeom (lido pelo servidor), com split > 150 MB."""
    tab = item["tabname"]
    size = os.path.getsize(src) if (not dry and os.path.exists(src)) else 0
    dg.sql(conn, f"DROP TABLE IF EXISTS {tab}", fetch=False, dry_run=dry)
    if size > GEOJSON_SPLIT_BYTES:
        LOG.info("geojson de %d MB: dividindo em blocos de 20000 feicoes", size // 2**20)
        dg.run(["bash", f"{dg.CFG['gits']}/preserv/src/splitGeojson.bash", os.path.basename(src), "20000"],
               cwd=os.path.dirname(src), dry_run=dry)
        parts = sorted(glob.glob(os.path.join(os.path.dirname(src), f"splited*_{os.path.basename(src)}")),
                       key=lambda p: int(re.search(r"splited(\d+)_", p).group(1)))
        for i, part in enumerate(parts):
            verb = f"CREATE TABLE {tab} AS" if i == 0 else f"INSERT INTO {tab}"
            dg.sql(conn, f"{verb} SELECT * FROM geojson_readfile_features_jgeom(%s, null) WHERE jgeom->'type' IS NOT NULL",
                   (part,), fetch=False, dry_run=dry)
    else:
        dg.sql(conn, f"CREATE TABLE {tab} AS SELECT * FROM geojson_readfile_features_jgeom(%s, null) WHERE jgeom->'type' IS NOT NULL",
               (src,), fetch=False, dry_run=dry)


def load_csv(conn, pkg, item, src, dry):
    """Template isCsv: xlsx2csv / iconv + dos2unix quando preciso, depois fdw_generate_direct_csv."""
    prep, lconf, tab = item["prep"], item["conf"], item["tabname"]
    delim = prep.get("delimiter") or lconf.get("delimiter") or ","
    path = src
    if prep.get("isXlsx"):
        csv_out = os.path.splitext(src)[0] + ".csv"
        dg.run(["xlsx2csv", "-i", *str(lconf.get("method_opts") or "").split(), src, csv_out], dry_run=dry)
        path = csv_out
    if not charset_is_utf8(prep):
        conv = os.path.splitext(path)[0] + ".unix_utf8.csv"
        dg.run(f"iconv -f {dg.sh_quote(prep.get('charset'))} -t UTF-8 {dg.sh_quote(path)} | dos2unix > {dg.sh_quote(conv)}", dry_run=dry)
        path = conv
    elif prep.get("lineending") or has_crlf(path, dry):
        dg.run(["dos2unix", path], dry_run=dry)
    dg.sql(conn, f"DROP FOREIGN TABLE IF EXISTS {tab} CASCADE", fetch=False, dry_run=dry)
    dg.sql(conn, "SELECT ingest.fdw_generate_direct_csv(%s, %s, %s)", (path, tab, delim), dry_run=dry)
    return path


def has_crlf(path, dry):
    """CSV com fim de linha Windows: o cabecalho viraria coluna 'nome\\r' na foreign table."""
    if dry or not os.path.isfile(path):
        return False
    with open(path, "rb") as fh:
        return b"\r\n" in fh.read(65536)


def valid_utf8(path):
    """True se o arquivo inteiro e UTF-8 valido (iconv, rapido mesmo em centenas de MB)."""
    return subprocess.run(["iconv", "-f", "UTF-8", "-t", "UTF-8", "-o", "/dev/null", path],
                          capture_output=True).returncode == 0


def load_txt(conn, pkg, item, src, dry):
    prep, lconf, tab = item["prep"], item["conf"], item["tabname"]
    delim = prep.get("delimiter") or lconf.get("delimiter") or ","
    enc = prep.get("charsetcopy") or prep.get("charset") or "UTF8"
    if not dry and enc.upper().replace("-", "").replace("_", "") in ("UTF8", "SQLASCII") and not valid_utf8(src):
        # BA _pk0150.01: txt Latin-1 sem charset no yaml. Copiado cru (sql-ascii) entra no banco, mas a publicacao
        # quebra ('invalid byte sequence for encoding "UTF8": 0xc1' ao gerar o JSON). Converte antes, como o
        # load_csv faz para charsets declarados; o yaml nao muda.
        conv = src + ".utf8.txt"
        LOG.info("%s nao e UTF-8 valido: convertendo de Latin-1 (ISO-8859-1) para UTF-8 antes do COPY", os.path.basename(src))
        dg.run(f"iconv -f ISO-8859-1 -t UTF-8 {dg.sh_quote(src)} > {dg.sh_quote(conv)}", dry_run=dry)
        src, enc = conv, "UTF8"
    dg.sql(conn, f"DROP TABLE IF EXISTS {tab} CASCADE", fetch=False, dry_run=dry)
    dg.sql(conn, "SELECT ingest.copy_tabular_data(%s, %s, %s, %s)", (src, tab, enc, delim), dry_run=dry)


# ------------------------------------------------------------ ingestao
def clean_sql_view(text, mvars):
    """Remove continuacoes de linha '\\' (heranca do makefile) e substitui $(tabname), $(srid), $(sandbox).
    No makefile o SQL passa por 'psql -c "..."' no bash: \\" e \" sao uma aspa dupla literal (_pk0001.05)."""
    text = re.sub(r"\\\s*\n", "\n", text)
    text = text.replace('\\\\"', '"').replace('\\"', '"')
    return subst_make(text, mvars)


def friendly_view(pkg, item):
    base = re.sub(r"[^a-z0-9]+", "_", f"{pkg.isolabel_ext}_{item['name']}".lower()).strip("_")
    return f"vw_{base}"


def table_info(conn, tab, dry_run):
    cols = dg.sql(conn, "SELECT column_name, data_type FROM information_schema.columns WHERE table_name=%s ORDER BY ordinal_position", (tab,), dry_run=dry_run)
    g = dg.sql_one(conn, "SELECT srid, type FROM geometry_columns WHERE f_table_name=%s", (tab,), dry_run=dry_run) or {}
    return [f"{r['column_name']}:{r['data_type']}" for r in cols], g.get("srid"), g.get("type")


def reset_layer(conn, item, dry_run):
    ft = dg.sql_one(conn, "SELECT ftid FROM ingest.fdw_feature_type WHERE ftname=%s", (item["layername"],), dry_run=dry_run)
    if dry_run:
        return
    if not ft:
        raise LookupError(f"ftname '{item['layername']}' nao existe em feature_type")
    ids = [r["id"] for r in dg.sql(conn, "SELECT id FROM ingest.donated_packcomponent WHERE packvers_id=%s AND ftid=%s",
                                   (item["packvers_id"], ft["ftid"]))]
    if ids:
        LOG.warning("reset: removendo componente(s) %s do layer %s", ids, item["layername"])
        for t in ("feature_asis", "feature_asis_discarded", "cadastral_asis"):
            dg.sql(conn, f"DELETE FROM ingest.{t} WHERE file_id = ANY(%s)", (ids,), fetch=False)
        dg.sql(conn, "DELETE FROM ingest.donated_packcomponent WHERE id = ANY(%s)", (ids,), fetch=False)


NESTLOOP_SMALL = int(os.environ.get("DG_INGEST_NESTLOOP_SMALL", "500000"))


def tune_planner(conn, dry):
    """Antes de cada any_load: estatistica atual de ingest.feature_asis e nested loop so quando a tabela e grande.

    Banco recem-criado: a estatistica diz 'poucas linhas', o planejador estima 1 linha e a deduplicacao vira
    Nested Loop entre os CTEs de duplicados, quadratico (RN _pk0149.01: 325 s num banco cheio, > 20 min num novo).
    Banco cheio: sem nested loop as buscas por (file_id, kx_ghs9) deixam o indice e viram varreduras da tabela
    inteira (RJ via: 414 s com nested loop, > 30 min sem). Logo: ANALYZE sempre; enable_nestloop = off so
    enquanto feature_asis tiver menos de DG_INGEST_NESTLOOP_SMALL linhas (default 500000; 0 desliga o ajuste)."""
    if dry or NESTLOOP_SMALL <= 0:
        return
    st = dg.sql_one(conn, "SELECT c.reltuples::bigint AS n, s.n_mod_since_analyze AS mod FROM pg_class c "
                          "JOIN pg_stat_user_tables s ON s.relid = c.oid WHERE c.oid = 'ingest.feature_asis'::regclass") or {}
    # ANALYZE (~0,7 s em 9 GB) so quando mudou o bastante desde o ultimo: _pk0001.04 chama any_load 5570 vezes
    if (st.get("mod") or 0) > max(50000, 0.05 * (st.get("n") or 0)):
        dg.sql(conn, "ANALYZE ingest.feature_asis", fetch=False)
    row = dg.sql_one(conn, "SELECT reltuples::bigint AS n FROM pg_class WHERE oid = 'ingest.feature_asis'::regclass") or {}
    small = (row.get("n") or 0) < NESTLOOP_SMALL
    dg.sql(conn, f"SET enable_nestloop = {'off' if small else 'on'}", fetch=False)
    LOG.info("planejador: feature_asis ~%s linhas -> enable_nestloop = %s", row.get("n"), "off" if small else "on")


def any_load(conn, item, fileref, target, tabcols, is_first, dry):
    prep, lconf = item["prep"], item["conf"]
    tune_planner(conn, dry)
    id_profile = int(prep.get("id_profile_params") or lconf.get("id_profile_params") or (1 if item["name"] == "geoaddress" else 5))
    buffer_type = int(prep.get("buffer_type") or lconf.get("buffer_type") or 1)
    args = (item["method"], fileref, item["layername"], target, item["packvers_id"], item["file"]["file"],
            tabcols, id_profile, buffer_type, is_first)
    part = prep.get("partition_by") or lconf.get("partition_by")
    if part:
        # como o template common001_pgAny_load: p_check_file_id_exist=false no any_load_loop, senao a 2a particao
        # em diante e recusada ("data ingested before"; validado em 2026-11-03 no CO _pk0006.02: 1122 de 1123 particoes recusadas)
        dg.sql(conn, "CALL ingest.any_load_loop(%s, %s, %s, %s, %s::bigint, %s, %s::text[], %s, %s, %s, 'geom', true, %s)",
               args[:-1] + (False, str(part)), fetch=False, dry_run=dry)
        return f"any_load_loop partition_by={part}"
    row = dg.sql_one(conn, "SELECT ingest.any_load(%s, %s, %s, %s, %s::bigint, %s, %s::text[], %s, %s, %s) AS msg", args, dry_run=dry)
    return (row or {}).get("msg", "")


def ingest_layer(conn, pkg, item, args):
    dry = args.dry_run
    method, lconf, prep, tab = item["method"], item["conf"], item["prep"], item["tabname"]
    LOG.info("==== %s | layer %s (%s) | tabela %s | packvers %s", pkg.isolabel_ext, item["layername"], method, tab, item["packvers_id"])
    if method == "none":
        return {"layer": item["layername"], "status": "skipped", "detail": "method none"}
    if method not in SUPPORTED:
        return {"layer": item["layername"], "status": "unsupported",
                "detail": "osm2sql: fluxo OpenStreetMap (osm2pgsql + ingest.osm_load)" if method == "osm2sql" else f"method {method}"}

    perf = {"s_extract": 0.0, "s_load": 0.0, "s_anyload": 0.0, "bytes": 0}
    t0 = time.time()
    extract(pkg, item, dry)
    sources = find_sources(pkg, item, dry)
    perf["s_extract"] = round(time.time() - t0, 1)
    perf["bytes"] = sum(source_bytes(s) for s in sources) if not dry else 0
    if args.reset:
        reset_layer(conn, item, dry)

    sql_view = lconf.get("sql_view")
    sql_select = list(prep.get("sql_select") or lconf.get("sql_select") or [])
    view_tech, view_nice = f"vw{item['p']}_{tab}", friendly_view(pkg, item)
    objects = {"table": tab, "view": view_tech if sql_view else None, "view_analista": view_nice}
    msgs, columns = [], []

    # unidades de carga: (fonte para ogr/sql, fileref para any_load, is_first)
    if method == "shp2sqlparalell":
        units = [(sources, sources[0], True)]                    # tudo numa tabela, um any_load
    else:
        # Igual ao template common003_shp2pgsql.mustache: cada arquivo e carregado na mesma tabela e o any_load
        # recebe SEMPRE o primeiro arquivo como fileref ($(find ... | head -n 1)), entao todos os arquivos do layer
        # viram UM componente (um file_id). p_check_file_id_exist: {{isFirst}} na lista orig_filename;
        # 'false' fixo no caminho orig_subfilename.
        sub = bool(lconf.get("orig_subfilename"))
        units = [([s], sources[0], (False if sub else i == 0)) for i, s in enumerate(sources)]

    # sql_select pode ser uma lista por arquivo quando orig_filename e lista (Araucaria, Cali): [[cols arq1],[cols arq2]]
    nested = bool(sql_select) and isinstance(sql_select[0], (list, tuple))
    mv = make_vars(pkg, item)
    for k, (srcs, fileref, is_first) in enumerate(units):
        cols_u = list(sql_select[min(k, len(sql_select) - 1)]) if nested else sql_select
        cols_u = [subst_make(str(c), mv) for c in cols_u]
        dg.sql(conn, f"DROP VIEW IF EXISTS {view_nice}", fetch=False, dry_run=dry)
        dg.sql(conn, f"DROP VIEW IF EXISTS {view_tech}", fetch=False, dry_run=dry)
        t0 = time.time()
        if method in OGR_SHP:
            for i, s in enumerate(srcs):
                load_shp(pkg, item, s, dry, append=(i > 0))
            fix_fid_column(conn, tab, dry)
        elif method in OGR_OTHER:
            load_ogr(pkg, item, srcs[0], dry)
            if method == "gdb2sql":  # any_load faz pg_stat_file no fileref: gdb e diretorio, usa arquivo dummy (como o template)
                fileref = os.path.join(srcs[0], "random_data_file")
                dg.run(["dd", "if=/dev/urandom", f"of={fileref}", "bs=1M", "count=1", "status=none"], dry_run=dry)
        elif method == "geojson2sql":
            load_geojson(conn, pkg, item, srcs[0], dry)
        elif method == "csv2sql":
            fileref = load_csv(conn, pkg, item, srcs[0], dry)
        elif method == "txt2sql":
            load_txt(conn, pkg, item, srcs[0], dry)
        perf["s_load"] += round(time.time() - t0, 1)

        columns, srid, gtype = table_info(conn, tab, dry)
        LOG.info("%s: srid=%s tipo=%s colunas=%s", tab, srid, gtype, ", ".join(columns))
        objects["srid"] = srid
        if not dry and method in OGR_SHP | OGR_OTHER and srid in (None, 0):
            raise RuntimeError(f"{tab} carregada sem SRID: informe srid (codec:descr_encode) ou srid_proj no make_conf.yaml")

        target = tab
        if sql_view:
            target = view_tech
            dg.sql(conn, f"CREATE VIEW {view_tech} AS {clean_sql_view(sql_view, make_vars(pkg, item))}", fetch=False, dry_run=dry)
        dg.sql(conn, f"CREATE VIEW {view_nice} AS SELECT * FROM {target}", fetch=False, dry_run=dry)
        n = dg.sql_one(conn, f"SELECT count(*) AS n FROM {view_nice}", dry_run=dry) or {}
        LOG.info("%s: %s linhas", view_nice, n.get("n", "?"))
        if args.stage == "load":
            continue
        t0 = time.time()
        msgs.append(any_load(conn, item, fileref, target, [] if sql_view else cols_u, is_first, dry))
        perf["s_anyload"] += round(time.time() - t0, 1)
    LOG.info("tempos %s: extracao %ss, carga %ss, any_load %ss, fonte %.1f MB", item["layername"],
             perf["s_extract"], perf["s_load"], perf["s_anyload"], perf["bytes"] / 1e6)

    if args.stage == "load":
        return {"layer": item["layername"], "status": "loaded", "sources": sources, "objects": objects, "columns": columns,
                "perf": perf, "detail": f"so carga: testar com SELECT * FROM {view_nice} LIMIT 10"}
    # template: any_load_assign apos a carga no caminho orig_subfilename e quando orig_filename e lista
    if lconf.get("orig_subfilename") or prep.get("orig_filename_array_first") or len(units) > 1:
        dg.sql(conn, "SELECT ingest.any_load_assign(%s, %s, %s::bigint)", (sources[0], item["layername"], item["packvers_id"]), dry_run=dry)
    if args.drop_tables:
        dg.sql(conn, f"DROP VIEW IF EXISTS {view_nice}", fetch=False, dry_run=dry)
        dg.sql(conn, f"DROP VIEW IF EXISTS {view_tech}", fetch=False, dry_run=dry)
        drop_table(conn, item, dry)
        objects = {}
    return {"layer": item["layername"], "status": "ok", "sources": sources, "any_load": msgs, "objects": objects,
            "columns": columns, "perf": perf}


def source_bytes(path):
    """Bytes da fonte: arquivo, ou pasta (gdb) somada; shapefile soma .shp+.dbf+.shx."""
    try:
        if os.path.isdir(path):
            return sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(path) for f in fs)
        if path.lower().endswith(".shp"):
            base = path[:-4]
            return sum(os.path.getsize(base + e) for e in (".shp", ".dbf", ".shx") if os.path.exists(base + e))
        return os.path.getsize(path)
    except OSError:
        return 0


def perf_rows(pkg, results, by_ft):
    """Linhas de desempenho por layer (relatorio + CSV acumulado DG_METRICS)."""
    rows = []
    for r in results:
        pf = r.get("perf")
        if not pf:
            continue
        row = by_ft.get(r["layer"]) or {}
        n_orig, n_ok = row.get("n_original") or 0, row.get("n_feature_asis") or 0
        tot = pf["s_extract"] + pf["s_load"] + pf["s_anyload"]
        rows.append({"layer": r["layer"], "status": r["status"], "mb": round(pf["bytes"] / 1e6, 1),
                     "n_original": n_orig, "n_feature_asis": n_ok,
                     "s_extract": pf["s_extract"], "s_load": pf["s_load"], "s_anyload": pf["s_anyload"], "s_total": round(tot, 1),
                     "feat_s_load": int(n_orig / pf["s_load"]) if pf["s_load"] and n_orig else None,
                     "feat_s_anyload": int(n_orig / pf["s_anyload"]) if pf["s_anyload"] and n_orig else None,
                     "mb_s_total": round(pf["bytes"] / 1e6 / tot, 2) if tot else None})
    return rows


PERF_COLS = ["layer", "status", "mb", "n_original", "n_feature_asis", "s_extract", "s_load", "s_anyload", "s_total",
             "feat_s_load", "feat_s_anyload", "mb_s_total"]


def save_metrics(pkg, rows, args):
    """Acrescenta as linhas ao CSV acumulado (DG_METRICS, default <pg_io>/metrics/ingest_metrics.csv)."""
    path = os.environ.get("DG_METRICS") or os.path.join(dg.CFG["pg_io"], "metrics", "ingest_metrics.csv")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    new = not os.path.exists(path)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with open(path, "a", encoding="utf-8") as fh:
        if new:
            fh.write(",".join(["quando", "pg_db", "isolabel_ext", "pack", "host"] + PERF_COLS) + "\n")
        for r in rows:
            fh.write(",".join(str(x if x is not None else "") for x in
                              [stamp, args.pg_db, pkg.isolabel_ext, f"_pk{pkg.pack_number}", socket.gethostname()]
                              + [r[c] for c in PERF_COLS]) + "\n")
    return path


# ------------------------------------------------------------ joins
def component_exists(conn, packvers_id, ftname, dry_run):
    r = dg.sql_one(conn, "SELECT c.id FROM ingest.donated_packcomponent c JOIN ingest.fdw_feature_type f USING (ftid) "
                         "WHERE c.packvers_id=%s AND f.ftname=%s", (packvers_id, ftname), dry_run=dry_run)
    return dry_run or bool(r)


def run_joins(conn, pkg, args, wanted=None):
    """ingest.join(layer, col, file, cad, col, file) por par (chave 'joins' do gerador).
    Com --layer, so os pares que envolvem os layers pedidos (geometrico ou cadastral)."""
    results = []
    for j in pkg.joins():
        if wanted and not ({j["key"], j["cad"].rsplit("_", 1)[0]} & wanted):
            continue
        label = f"{j['layer']} x {j['cad']} ({j['layer_col']} = {j['cad_col']})"
        missing = [n for n, pv in ((j["layer"], j["layer_packvers"]), (j["cad"], j["cad_packvers"]))
                   if not component_exists(conn, pv, n, args.dry_run)]
        if missing:
            results.append({"join": label, "status": "skipped", "detail": f"nao ingerido: {missing}"})
            continue
        LOG.info("==== join %s", label)
        try:
            r = dg.sql_one(conn, "SELECT ingest.join(%s, %s, %s, %s, %s, %s) AS msg",
                           (j["layer"], j["layer_col"], j["layer_file"], j["cad"], j["cad_col"], j["cad_file"]), dry_run=args.dry_run)
            results.append({"join": label, "status": "ok", "detail": (r or {}).get("msg", "")})
        except Exception as e:  # noqa: BLE001
            LOG.exception("join %s falhou", label)
            results.append({"join": label, "status": "error", "detail": str(e)[:800]})
    return results


# ------------------------------------------------------------ main
def layer_line(r, by_ft=None):
    """Linha do relatorio: primeiro o que um humano confere (layer, view com nome da cidade, contagens);
    os nomes tecnicos com codigo do pacote (tabela pk..., view vw<N>_pk...) vao numa linha separada."""
    o = dict(r.get("objects") or {})
    nice = o.pop("view_analista", None)
    v = (by_ft or {}).get(r["layer"]) or {}
    line = f"- {r['layer'].split('_')[0]}: {r['status']} {r.get('detail', '')}".rstrip()
    if v.get("n_original") is not None:
        line += f" | aceitas {v.get('n_feature_asis') or 0} de {v.get('n_original')}"
    if nice:
        line += f"\n    conferir: SELECT * FROM {nice}"
    objs = ", ".join(f"{k}={val}" for k, val in o.items() if val)
    if objs:
        line += f"\n    tecnico: {objs}"
    if r.get("columns"):
        line += f"\n    colunas: {', '.join(r['columns'][:40])}"
    if r.get("retry"):
        line += f"\n    retry: {r['retry']}"
    return line


def main():
    ap = dg.common_args(argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter))
    ap.add_argument("--stage", choices=["load", "all"], default="all",
                    help="load: so carrega tabela bruta e cria views (sem any_load), para o analista testar")
    ap.add_argument("--no-join", dest="join", action="store_false", help="nao executar ingest.join dos pares layer_ext + cad*_cmpl")
    ap.add_argument("--no-reset", dest="reset", action="store_false", help="nao remover componente anterior do layer")
    ap.add_argument("--drop-tables", action="store_true", help="apagar tabela bruta e views no fim (default: manter para analise)")
    ap.add_argument("--clean-sandbox", action="store_true", help="apagar o sandbox no fim (default: manter)")
    args = ap.parse_args()
    dg.setup_logging(args.verbose)
    dg.apply_args(args)

    conn = dg.connect(args.pg_db)
    conn_dl = dg.connect(args.pg_datalake)
    pkg = dg.Package(args.pack_dir, conn, conn_dl)
    LOG.info("pacote: %s | sandbox %s | banco %s", pkg, pkg.sandbox, args.pg_db)
    if pkg.conf.get("openstreetmap") or pkg.prep.get("openstreetmap"):
        LOG.warning("pacote tem bloco 'openstreetmap' (osm2pgsql): nao tratado por este script")
    wanted = {l for l in (args.layers or "").split(",") if l}
    unknown = wanted - set(pkg.layers)
    if unknown:
        sys.exit(f"layer(s) {sorted(unknown)} nao existem no make_conf.yaml; disponiveis: {sorted(pkg.layers)}")

    results, failed = [], []
    for item in pkg.layer_items():
        if wanted and item["name"] not in wanted:
            continue
        try:
            results.append(ingest_layer(conn, pkg, item, args))
        except Exception as e:  # noqa: BLE001
            LOG.exception("layer %s falhou", item["name"])
            results.append({"layer": item["layername"], "status": "error", "detail": str(e)[:1500],
                            "objects": {"table": item["tabname"], "view_analista": friendly_view(pkg, item)},
                            "retry": f"python01_ingest.py {pkg.dir} --pg-db {args.pg_db} --layer {item['name']}"})
            failed.append(item["name"])

    joins = run_joins(conn, pkg, args, wanted) if (args.join and args.stage == "all") else []
    failed += [r["join"] for r in joins if r["status"] == "error"]

    if args.clean_sandbox and not args.dry_run and pkg.sandbox.exists():
        shutil.rmtree(pkg.sandbox, ignore_errors=True)

    rows = [] if args.dry_run else dg.report_rows(conn, pack_id=pkg.pack_id)
    cols = ["ftname", "file_id", "proc_step", "n_original", "n_feature_asis", "n_discarded", "pct_discarded",
            "duplicate", "nointersects", "invalid", "invalid_type", "size", "size_unit", "bbox_km2"]
    # layer "ok" para o any_load mas sem nenhuma feicao aceita = erro de dados (ex.: tipo de geometria errado)
    if args.stage == "all":
        by_ft = {r["ftname"]: r for r in rows}
        for r in results:
            row = by_ft.get(r["layer"])
            if pkg.is_cad(r["layer"].split("_")[0]):
                continue                      # cadastral_asis, sem geometria: feature_asis fica vazio mesmo
            if r["status"] == "ok" and row and (row.get("n_original") or 0) > 0 and not (row.get("n_feature_asis") or 0):
                reasons = {k: row.get(k) for k in ("duplicate", "nointersects", "invalid", "invalid_type", "empty", "null", "small")
                           if row.get(k)}
                r["status"] = "error"
                r["detail"] = f"nenhuma feicao aceita: {row.get('n_discarded')} de {row.get('n_original')} descartadas {reasons}"
                r["retry"] = f"python01_ingest.py {pkg.dir} --pg-db {args.pg_db} --layer {r['layer'].split('_')[0]}"
                failed.append(r["layer"])
    status = "FALHOU" if failed else "OK"
    perf = perf_rows(pkg, results, {r["ftname"]: r for r in rows})
    metrics_path = save_metrics(pkg, perf, args) if (perf and not args.dry_run) else None
    text = (
        f"python01_ingest {status} | {pkg} | banco {args.pg_db}\n"
        f"pasta: {pkg.dir}\n\n"
        + "\n".join(layer_line(r, {x["ftname"]: x for x in rows}) for r in results)
        + ("\n\nDesempenho (segundos; feat_s = feicoes originais por segundo):\n" + dg.fmt_table(perf, PERF_COLS)
           + (f"\nacumulado em: {metrics_path}" if metrics_path else "") if perf else "")
        + ("\n\nJoins:\n" + "\n".join(f"- {r['join']}: {r['status']} {r.get('detail', '')}" for r in joins) if joins else "")
        + "\n\nValidacao (ingest.vw06ingest_report):\n" + dg.fmt_table(rows, cols)
        + f"\n\nSandbox mantido em {pkg.sandbox}. Objetos de analise ficam no banco {args.pg_db} ate a proxima execucao (ou --drop-tables)."
        + ("\n\nCorrija make_conf.yaml e reexecute o layer (ver 'retry' acima).\n" if failed
           else "\n\nTeste as views do analista e, se o sql_view estiver correto, rode novamente sem --stage load.\n" if args.stage == "load"
           else "\n\nProximo passo: revisar e, se aprovado, rodar python02_publish.py na mesma pasta.\n")
    )
    dg.finish("python01_ingest_" + pkg.isolabel_ext, f"[preserv] ingestao {status}: {pkg.isolabel_ext} _pk{pkg.pack_number}",
              text, {"package": str(pkg), "pg_db": args.pg_db, "results": results, "joins": joins, "report": rows,
                     "perf": perf}, args)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
