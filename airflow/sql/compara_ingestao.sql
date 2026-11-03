-- Validacao python01 x makefile oficial: rodar o MESMO pacote nos dois bancos e comparar a saida.
--   makefile:  cd <pasta do pacote>; TERM=xterm make me pg_db=ingest21 nointeraction=y < /dev/null
--              TERM=xterm make all_layers all_joins pg_db=ingest21 nointeraction=y < /dev/null
--   python01:  python3 python01_ingest.py <pasta do pacote> --pg-db ingest20 --no-mail
--   comparar:  psql postgres://postgres@localhost/ingest21 -v cidade=BR-PR-Araucaria -f compara_ingestao.sql > /tmp/mk.txt
--              psql postgres://postgres@localhost/ingest20 -v cidade=BR-PR-Araucaria -f compara_ingestao.sql > /tmp/py.txt
--              diff /tmp/mk.txt /tmp/py.txt          (sem saida = identico)
\pset footer off
\pset format unaligned
SELECT v.ftname                                   AS layer,
       count(DISTINCT v.id)                       AS componentes,
       (SELECT sum((x.lineage->'statistics'->>0)::bigint) FROM ingest.vw03full_layer_file x
         WHERE x.isolabel_ext = :'cidade' AND x.ftname = v.ftname) AS n_original,
       count(fa.*)                                AS n_feature_asis,
       md5(string_agg(fa.feature_id::text || ST_AsBinary(fa.geom)::text, '|' ORDER BY fa.feature_id)) AS md5_geom,
       md5(string_agg(fa.properties::text, '|' ORDER BY fa.feature_id))                              AS md5_propriedades,
       md5(string_agg(fa.properties::text || ST_AsBinary(fa.geom)::text, '|' ORDER BY fa.properties::text || ST_AsBinary(fa.geom)::text)) AS md5_conjunto
FROM ingest.vw03full_layer_file v
LEFT JOIN ingest.feature_asis fa ON fa.file_id = v.id
WHERE v.isolabel_ext = :'cidade'
GROUP BY v.ftname
ORDER BY v.ftname;
-- cadastrais (cadparcel, address...): linhas em cadastral_asis
SELECT v.ftname AS layer_cadastral, count(ca.*) AS n_cadastral_asis,
       md5(string_agg(ca.properties::text, '|' ORDER BY ca.properties::text)) AS md5_propriedades
FROM ingest.vw03full_layer_file v
JOIN ingest.cadastral_asis ca ON ca.file_id = v.id
WHERE v.isolabel_ext = :'cidade'
GROUP BY v.ftname
ORDER BY v.ftname;
