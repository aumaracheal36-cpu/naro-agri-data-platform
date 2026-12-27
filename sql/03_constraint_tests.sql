-- =====================================================================
-- NARO Agricultural Data Platform - Milestone 3
-- 03_constraint_tests.sql : proves the DATABASE ITSELF refuses bad data
--
-- Python already cleans the data, but the warehouse is a second line of
-- defence (in case someone loads data another way). Every INSERT below
-- is deliberately wrong, so EVERY ONE SHOULD FAIL with a red error.
-- A red error here is the correct result.
--
-- Run each statement separately (cursor on the line, Ctrl+Enter) and
-- screenshot the Output panel showing the errors.
-- Nothing is saved: the statements fail before writing anything.
-- =====================================================================

USE naro_dw;

-- TEST 1. Negative price  -> expected: Error 3819 Check constraint 'ck_price_positive' is violated
INSERT INTO fact_market_price (market_price_id, date_key, district_id, crop_id, price_ugx_per_kg,
                               submitted_by, submission_channel, ingestion_path)
VALUES ('TEST001', 20250106, 'D001', 'C001', -500, 'Officer 01', 'Mobile form', 'mobile_sync');

-- TEST 2. Unknown district D999 -> expected: Error 1452 foreign key constraint fails (fk_price_district)
INSERT INTO fact_market_price (market_price_id, date_key, district_id, crop_id, price_ugx_per_kg,
                               submitted_by, submission_channel, ingestion_path)
VALUES ('TEST002', 20250106, 'D999', 'C001', 1200, 'Officer 01', 'Mobile form', 'mobile_sync');

-- TEST 3. Impossible date 2025-13-40 (no such date_key) -> expected: Error 1452 (fk_price_date)
INSERT INTO fact_market_price (market_price_id, date_key, district_id, crop_id, price_ugx_per_kg,
                               submitted_by, submission_channel, ingestion_path)
VALUES ('TEST003', 20251340, 'D001', 'C001', 1200, 'Officer 01', 'Mobile form', 'mobile_sync');

-- TEST 4. Planted area of zero -> expected: Error 3819 Check constraint 'ck_prod_area' is violated
INSERT INTO fact_production (production_record_id, farm_id, farmer_id, district_id, crop_id, season,
                             season_year, season_half, area_planted_ha, production_quantity_kg,
                             yield_kg_per_ha, source_system)
VALUES ('TEST004', 'FM0001_1', 'F0001', 'D001', 'C001', '2025A', 2025, 'A', 0, 500, 0, 'test');

-- TEST 5. Temperature of 85 C -> expected: Error 3819 Check constraint 'ck_weather_temp' is violated
INSERT INTO fact_weather (observation_id, date_key, district_id, temperature_c, rainfall_mm)
VALUES ('TEST005', 20250107, 'D001', 85, 10);

-- TEST 6. Second price for the same district, crop and date -> expected: Error 1062 Duplicate entry (uq_price_grain)
INSERT INTO fact_market_price (market_price_id, date_key, district_id, crop_id, price_ugx_per_kg,
                               submitted_by, submission_channel, ingestion_path)
SELECT 'TEST006', date_key, district_id, crop_id, 999, 'Officer 01', 'Mobile form', 'mobile_sync'
FROM fact_market_price LIMIT 1;

-- TEST 7. Deleting a district that still has data -> expected: Error 1451 Cannot delete a parent row
DELETE FROM dim_district WHERE district_id = 'D001';

-- Confirm nothing was written (expected: 0)
SELECT COUNT(*) AS test_rows_saved FROM fact_market_price WHERE market_price_id LIKE 'TEST%';
