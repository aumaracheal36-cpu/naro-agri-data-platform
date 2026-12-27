-- =====================================================================
-- NARO Agricultural Data Platform - Milestone 3
-- 02_verify_schema.sql : checks that the warehouse is complete and correct
--
-- Run AFTER  python src/load_mysql.py   (NARO ETL connection in Workbench).
-- Run each block separately: put the cursor inside it and press Ctrl+Enter,
-- then screenshot the result grid as evidence.
-- =====================================================================

USE naro_dw;

-- ---------------------------------------------------------------------
-- CHECK 1. Row counts - must match the gold files
--   expected: district 5, crop 8, date 730, farmer 500, farm 579,
--             production 1143, market price 2077, weather 180
-- ---------------------------------------------------------------------
SELECT 'dim_district' AS table_name, COUNT(*) AS row_count FROM dim_district
UNION ALL SELECT 'dim_crop',          COUNT(*) FROM dim_crop
UNION ALL SELECT 'dim_date',          COUNT(*) FROM dim_date
UNION ALL SELECT 'dim_farmer',        COUNT(*) FROM dim_farmer
UNION ALL SELECT 'dim_farm',          COUNT(*) FROM dim_farm
UNION ALL SELECT 'fact_production',   COUNT(*) FROM fact_production
UNION ALL SELECT 'fact_market_price', COUNT(*) FROM fact_market_price
UNION ALL SELECT 'fact_weather',      COUNT(*) FROM fact_weather;

-- ---------------------------------------------------------------------
-- CHECK 2. Orphan rows - facts pointing to dimensions that do not exist
--   expected: every orphan_rows = 0 (the foreign keys make this impossible,
--   this query proves it)
-- ---------------------------------------------------------------------
SELECT 'production -> farm' AS relationship, COUNT(*) AS orphan_rows
FROM fact_production p LEFT JOIN dim_farm f ON p.farm_id = f.farm_id WHERE f.farm_id IS NULL
UNION ALL
SELECT 'production -> crop', COUNT(*)
FROM fact_production p LEFT JOIN dim_crop c ON p.crop_id = c.crop_id WHERE c.crop_id IS NULL
UNION ALL
SELECT 'market price -> date', COUNT(*)
FROM fact_market_price m LEFT JOIN dim_date d ON m.date_key = d.date_key WHERE d.date_key IS NULL
UNION ALL
SELECT 'market price -> district', COUNT(*)
FROM fact_market_price m LEFT JOIN dim_district d ON m.district_id = d.district_id WHERE d.district_id IS NULL
UNION ALL
SELECT 'weather -> district', COUNT(*)
FROM fact_weather w LEFT JOIN dim_district d ON w.district_id = d.district_id WHERE d.district_id IS NULL;

-- ---------------------------------------------------------------------
-- CHECK 3. The bad records from the source data are NOT in the warehouse
--   expected: 0 rows
-- ---------------------------------------------------------------------
SELECT market_price_id AS record_id FROM fact_market_price
WHERE market_price_id IN ('MP00011', 'MP00023', 'MP00031')
UNION ALL
SELECT production_record_id FROM fact_production
WHERE production_record_id IN ('PR00006', 'PR00008');

-- ---------------------------------------------------------------------
-- CHECK 4. ...but they ARE documented in the data-quality log
--   expected: 14 rows covering the 11 seeded problems (farmer conflicts show the
--   detection rule AND the FAR-08 row recording which master value was used)
-- ---------------------------------------------------------------------
SELECT table_name, record_id, rule_id, severity, column_name, bad_value, new_value, message
FROM etl_dq_log
WHERE rule_id <> 'PRD-11'
ORDER BY table_name, record_id;

-- ---------------------------------------------------------------------
-- CHECK 5. A first star-schema query: average maize price per district
--   (fact table joined to three dimensions)
-- ---------------------------------------------------------------------
SELECT d.district_name,
       c.crop_name,
       COUNT(*)                          AS price_reports,
       ROUND(AVG(m.price_ugx_per_kg), 0) AS avg_price_ugx_per_kg,
       MIN(dt.full_date)                 AS first_report,
       MAX(dt.full_date)                 AS last_report
FROM fact_market_price m
JOIN dim_district d ON d.district_id = m.district_id
JOIN dim_crop     c ON c.crop_id     = m.crop_id
JOIN dim_date     dt ON dt.date_key  = m.date_key
WHERE c.crop_name = 'Maize'
GROUP BY d.district_name, c.crop_name
ORDER BY avg_price_ugx_per_kg DESC;

-- ---------------------------------------------------------------------
-- CHECK 6. Geospatial query: farms within 5 km of Masaka district centre
--   ST_Distance_Sphere returns metres between two longitude/latitude points
-- ---------------------------------------------------------------------
SELECT f.farm_id,
       f.farm_area_ha,
       f.soil_type,
       ROUND(ST_Distance_Sphere(f.location,
             POINT(d.centroid_longitude, d.centroid_latitude)) / 1000, 2) AS km_from_centre
FROM dim_farm f
JOIN dim_district d ON d.district_id = f.district_id
WHERE d.district_name = 'Masaka'
  AND ST_Distance_Sphere(f.location, POINT(d.centroid_longitude, d.centroid_latitude)) <= 5000
ORDER BY km_from_centre;

-- ---------------------------------------------------------------------
-- CHECK 7. Load audit - file rows vs table rows for every load
-- ---------------------------------------------------------------------
SELECT run_id, table_name, rows_in_file, rows_in_table, status, loaded_at
FROM etl_load_audit
ORDER BY loaded_at DESC, table_name
LIMIT 8;
