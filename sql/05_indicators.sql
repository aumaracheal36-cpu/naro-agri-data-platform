-- =====================================================================
-- NARO Agricultural Data Platform - Milestone 4
-- 05_indicators.sql : the analytical indicators
--
-- PART A creates VIEWS (saved queries). Power BI and Workbench can both
--        read them like tables, so each indicator is defined ONCE.
-- PART B queries the views - run each block with Ctrl+Enter and
--        screenshot the result as evidence.
--
-- Run with the NARO ETL connection. Safe to run again.
--
-- Indicators
--   IND-1  Crop yield by district, crop and season (kg/ha)
--   IND-2  Total production by district and season (tonnes)
--   IND-3  Market-price change week on week (%)
--   IND-4  Market-price volatility and spread between districts
--   IND-5  Seasonal rainfall and temperature vs. yield (climate risk)
--   IND-6  Data freshness: offline-sync delay by district
--   IND-7  Farmer profile: farmers, female share, farm size by district
-- =====================================================================

USE naro_dw;

-- =====================================================================
-- PART A - VIEWS
-- =====================================================================

-- IND-1 / IND-2  Yield and production.
-- Yield is AREA-WEIGHTED: total kg / total ha. A plain average of farm
-- yields would let a 0.1 ha plot count as much as a 7 ha farm.
CREATE OR REPLACE VIEW vw_yield_district_crop_season AS
SELECT  d.district_name,
        c.crop_name,
        p.season,
        COUNT(*)                                                  AS farm_records,
        ROUND(SUM(p.area_planted_ha), 1)                          AS area_planted_ha,
        ROUND(SUM(p.production_quantity_kg) / 1000, 1)            AS production_tonnes,
        ROUND(SUM(p.production_quantity_kg) / SUM(p.area_planted_ha), 0) AS yield_kg_per_ha
FROM fact_production p
JOIN dim_district d ON d.district_id = p.district_id
JOIN dim_crop     c ON c.crop_id     = p.crop_id
GROUP BY d.district_name, c.crop_name, p.season;

-- IND-3  Week-on-week price change, using the window function LAG()
CREATE OR REPLACE VIEW vw_price_weekly_change AS
SELECT  d.district_name,
        c.crop_name,
        dt.full_date                                               AS price_date,
        m.price_ugx_per_kg,
        LAG(m.price_ugx_per_kg) OVER w                             AS previous_price,
        ROUND(100 * (m.price_ugx_per_kg - LAG(m.price_ugx_per_kg) OVER w)
                  / LAG(m.price_ugx_per_kg) OVER w, 1)             AS pct_change_week
FROM fact_market_price m
JOIN dim_district d  ON d.district_id = m.district_id
JOIN dim_crop     c  ON c.crop_id     = m.crop_id
JOIN dim_date     dt ON dt.date_key   = m.date_key
WINDOW w AS (PARTITION BY m.district_id, m.crop_id ORDER BY m.date_key);

-- IND-4  Monthly average price per district and crop
CREATE OR REPLACE VIEW vw_price_monthly AS
SELECT  d.district_name,
        c.crop_name,
        dt.month_label,
        ROUND(AVG(m.price_ugx_per_kg), 0)  AS avg_price_ugx_per_kg,
        COUNT(*)                           AS price_reports
FROM fact_market_price m
JOIN dim_district d  ON d.district_id = m.district_id
JOIN dim_crop     c  ON c.crop_id     = m.crop_id
JOIN dim_date     dt ON dt.date_key   = m.date_key
GROUP BY d.district_name, c.crop_name, dt.month_label;

-- IND-5  Season-level climate vs. yield for each district AND crop
--        (weather is linked to seasons through dim_date.season; weather data covers 2025)
CREATE OR REPLACE VIEW vw_district_season_climate AS
SELECT  d.district_id,
        d.district_name,
        c.crop_name,
        w.season,
        w.season_rainfall_mm,
        w.avg_temperature_c,
        y.yield_kg_per_ha,
        y.production_tonnes
FROM (
        SELECT fw.district_id, dt.season,
               ROUND(SUM(fw.rainfall_mm), 1)    AS season_rainfall_mm,
               ROUND(AVG(fw.temperature_c), 1)  AS avg_temperature_c
        FROM fact_weather fw
        JOIN dim_date dt ON dt.date_key = fw.date_key
        GROUP BY fw.district_id, dt.season
     ) w
JOIN (
        SELECT district_id, season, crop_id,
               ROUND(SUM(production_quantity_kg) / SUM(area_planted_ha), 0) AS yield_kg_per_ha,
               ROUND(SUM(production_quantity_kg) / 1000, 1)                 AS production_tonnes
        FROM fact_production
        GROUP BY district_id, season, crop_id
     ) y ON y.district_id = w.district_id AND y.season = w.season
JOIN dim_district d ON d.district_id = w.district_id
JOIN dim_crop     c ON c.crop_id     = y.crop_id;

-- IND-6  Data freshness: how long mobile prices take to reach the platform
CREATE OR REPLACE VIEW vw_data_freshness AS
SELECT  d.district_name,
        COUNT(*)                                               AS price_reports,
        SUM(m.ingestion_path = 'mobile_sync')                  AS via_mobile_sync,
        SUM(m.ingestion_path = 'csv_upload')                   AS via_csv_upload,
        ROUND(AVG(m.sync_delay_days), 2)                       AS avg_sync_delay_days,
        ROUND(MAX(m.sync_delay_days), 1)                       AS max_sync_delay_days,
        ROUND(100 * AVG(m.sync_delay_days > 3), 1)             AS pct_mobile_over_3_days
FROM fact_market_price m
JOIN dim_district d ON d.district_id = m.district_id
GROUP BY d.district_name;

-- IND-7  Farmer and farm profile per district
CREATE OR REPLACE VIEW vw_farmer_profile AS
SELECT  d.district_name,
        COUNT(DISTINCT f.farmer_id)                                    AS farmers,
        ROUND(100 * SUM(f.sex = 'Female') / COUNT(DISTINCT f.farmer_id), 1) AS pct_female,
        ROUND(AVG(f.age_years), 1)                                     AS avg_age,
        (SELECT COUNT(*) FROM dim_farm fm WHERE fm.district_id = d.district_id) AS farms,
        (SELECT ROUND(AVG(fm.farm_area_ha), 2) FROM dim_farm fm WHERE fm.district_id = d.district_id) AS avg_farm_ha
FROM dim_farmer f
JOIN dim_district d ON d.district_id = f.district_id
GROUP BY d.district_id, d.district_name;

-- =====================================================================
-- PART B - INDICATOR QUERIES (run one block at a time)
-- =====================================================================

-- IND-1a  Which district gets the best maize yield, and how far is each from the national level?
SELECT  d.district_name,
        ROUND(SUM(p.production_quantity_kg) / SUM(p.area_planted_ha), 0) AS maize_yield_kg_ha,
        ROUND(100 * (SUM(p.production_quantity_kg) / SUM(p.area_planted_ha)
              / (SELECT SUM(production_quantity_kg) / SUM(area_planted_ha)
                 FROM fact_production WHERE crop_id = 'C001') - 1), 1) AS pct_vs_national
FROM fact_production p
JOIN dim_district d ON d.district_id = p.district_id
WHERE p.crop_id = 'C001'
GROUP BY d.district_name
ORDER BY maize_yield_kg_ha DESC;

-- IND-1b  Yield of every crop in every district (one row per district x crop)
SELECT district_name, crop_name,
       ROUND(SUM(production_tonnes) * 1000 / SUM(area_planted_ha), 0) AS yield_kg_per_ha
FROM vw_yield_district_crop_season
GROUP BY district_name, crop_name
ORDER BY crop_name, yield_kg_per_ha DESC;

-- IND-2  Production by district and season (tonnes)
SELECT district_name, season, ROUND(SUM(production_tonnes), 1) AS production_tonnes
FROM vw_yield_district_crop_season
GROUP BY district_name, season
ORDER BY district_name, season;

-- IND-3a  Largest weekly price jumps (possible shortages or data errors)
SELECT district_name, crop_name, price_date, previous_price, price_ugx_per_kg, pct_change_week
FROM vw_price_weekly_change
WHERE pct_change_week IS NOT NULL
ORDER BY ABS(pct_change_week) DESC
LIMIT 10;

-- IND-3b  Price change from January to December 2025 per crop (all districts)
SELECT  crop_name,
        ROUND(AVG(CASE WHEN month_label = '2025-01' THEN avg_price_ugx_per_kg END), 0) AS jan_price,
        ROUND(AVG(CASE WHEN month_label = '2025-12' THEN avg_price_ugx_per_kg END), 0) AS dec_price,
        ROUND(100 * (AVG(CASE WHEN month_label = '2025-12' THEN avg_price_ugx_per_kg END)
                   / AVG(CASE WHEN month_label = '2025-01' THEN avg_price_ugx_per_kg END) - 1), 1) AS pct_change_year
FROM vw_price_monthly
GROUP BY crop_name
ORDER BY pct_change_year DESC;

-- IND-4  Price volatility (coefficient of variation) and spread between districts
SELECT  c.crop_name,
        ROUND(AVG(m.price_ugx_per_kg), 0)                          AS avg_price,
        ROUND(100 * STDDEV_SAMP(m.price_ugx_per_kg) / AVG(m.price_ugx_per_kg), 1) AS volatility_cv_pct,
        (SELECT d.district_name FROM fact_market_price x JOIN dim_district d ON d.district_id = x.district_id
         WHERE x.crop_id = c.crop_id GROUP BY d.district_name ORDER BY AVG(x.price_ugx_per_kg) DESC LIMIT 1) AS dearest_district,
        (SELECT d.district_name FROM fact_market_price x JOIN dim_district d ON d.district_id = x.district_id
         WHERE x.crop_id = c.crop_id GROUP BY d.district_name ORDER BY AVG(x.price_ugx_per_kg) ASC LIMIT 1)  AS cheapest_district
FROM fact_market_price m
JOIN dim_crop c ON c.crop_id = m.crop_id
GROUP BY c.crop_id, c.crop_name
ORDER BY volatility_cv_pct DESC;

-- IND-5  Rainfall, temperature and MAIZE yield per district and season
SELECT district_name, season, season_rainfall_mm, avg_temperature_c, yield_kg_per_ha AS maize_yield_kg_ha
FROM vw_district_season_climate
WHERE crop_name = 'Maize'
ORDER BY district_name, season;

-- IND-6  Data freshness by district
SELECT * FROM vw_data_freshness ORDER BY avg_sync_delay_days DESC;

-- IND-7  Farmer profile by district
SELECT * FROM vw_farmer_profile ORDER BY farmers DESC;
