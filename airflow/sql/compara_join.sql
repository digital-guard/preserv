-- Conjuntos do ingest.join (A = layer geometrico, B = cadastro). Rodar nos dois bancos e comparar com diff.
--   psql postgres://postgres@localhost/ingest21 -v cidade=BR-SP-RibeiraoPreto -v layer=parcel_ext -v cad=cadparcel_cmpl \
--        -v col_a=cod_dv_log -v col_b=cod_dv_log -f compara_join.sql
\pset footer off
\pset format unaligned
WITH a AS (SELECT fa.feature_id, fa.properties FROM ingest.feature_asis fa JOIN ingest.vw03full_layer_file v ON v.id = fa.file_id
           WHERE v.isolabel_ext = :'cidade' AND v.ftname = :'layer'),
     b AS (SELECT ca.properties FROM ingest.cadastral_asis ca JOIN ingest.vw03full_layer_file v ON v.id = ca.file_id
           WHERE v.isolabel_ext = :'cidade' AND v.ftname = :'cad'),
     bdup AS (SELECT properties->:'col_b' AS k FROM b GROUP BY 1 HAVING count(*) > 1),
     bkeys AS (SELECT DISTINCT properties->:'col_b' AS k FROM b),
     akeys AS (SELECT DISTINCT properties->:'col_a' AS k FROM a),
     bcols AS (SELECT DISTINCT jsonb_object_keys(properties) AS c FROM b)
SELECT (SELECT count(*) FROM a)                                                     AS a_total,
       (SELECT count(*) FROM a WHERE properties->:'col_a' IN (SELECT k FROM bkeys)) AS a_com_par_em_b,
       (SELECT count(*) FROM a WHERE properties->:'col_a' IS NULL
                                  OR properties->:'col_a' NOT IN (SELECT k FROM bkeys)) AS a_sem_par,
       (SELECT count(*) FROM a WHERE properties ?| (SELECT array_agg(c) FROM bcols WHERE c <> :'col_b')) AS a_recebeu_dados_de_b,
       (SELECT count(*) FROM b)                                                     AS b_total,
       (SELECT count(*) FROM bdup)                                                  AS b_chaves_repetidas,
       (SELECT count(*) FROM b WHERE properties->:'col_b' NOT IN (SELECT k FROM akeys)) AS b_sem_par_em_a,
       md5((SELECT string_agg(properties::text, '|' ORDER BY feature_id) FROM a))   AS md5_a_apos_join;
