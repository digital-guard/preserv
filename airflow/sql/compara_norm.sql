-- Como compara_ingestao.sql, mas ignorando a ordem dentro de properties_agg (agregacao de geometrias duplicadas
-- sem ORDER BY no any_load oficial: a ordem varia entre execucoes). Ordena properties_agg por feature_id e tira
-- os vetores geom_cmp_* (que seguem a mesma ordem). uso: psql ... -v cidade=BR-MG-Contagem -f compara_norm.sql
\pset footer off
\pset format unaligned
WITH n AS (
  SELECT v.ftname, fa.feature_id, fa.geom,
         CASE WHEN fa.properties ? 'properties_agg'
              THEN (fa.properties - 'properties_agg' - 'geom_cmp_equals' - 'geom_cmp_frechet' - 'geom_cmp_intersec')
                   || jsonb_build_object('properties_agg',
                        (SELECT jsonb_agg(e ORDER BY (e->>'feature_id')::bigint) FROM jsonb_array_elements(fa.properties->'properties_agg') e))
              ELSE fa.properties END AS p
  FROM ingest.vw03full_layer_file v JOIN ingest.feature_asis fa ON fa.file_id = v.id
  WHERE v.isolabel_ext = :'cidade'
)
SELECT ftname AS layer, count(*) AS n_feature_asis,
       md5(string_agg(feature_id::text || ST_AsBinary(geom)::text, '|' ORDER BY feature_id)) AS md5_geom,
       md5(string_agg(feature_id::text || p::text, '|' ORDER BY feature_id)) AS md5_prop_normalizado,
       -- conteudo sem numeracao (yaml com row_number() OVER () sem ORDER BY): geometria + propriedades sem feature_id
       md5(string_agg(c, '|' ORDER BY c)) AS md5_conteudo
FROM (SELECT *, ST_AsBinary(geom)::text || (CASE WHEN p ? 'properties_agg'
              THEN p - 'properties_agg' || jsonb_build_object('properties_agg',
                   (SELECT jsonb_agg(e - 'feature_id' ORDER BY (e - 'feature_id')::text) FROM jsonb_array_elements(p->'properties_agg') e))
              ELSE p END)::text AS c FROM n) n2
GROUP BY ftname ORDER BY ftname;
