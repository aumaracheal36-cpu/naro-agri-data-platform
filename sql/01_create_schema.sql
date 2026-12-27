-- =====================================================================
-- NARO Agricultural Data Platform - Milestone 3
-- 01_create_schema.sql : star schema for the data warehouse naro_dw
--
-- Run in MySQL Workbench using the "NARO ETL" connection:
--   File > Open SQL Script > choose this file > click the lightning bolt
-- Safe to run again: it drops and recreates every table (data is reloaded
-- by src/load_mysql.py).
--
-- Design: a STAR SCHEMA
--   5 dimension tables  (who / what / where / when)
--   3 fact tables       (the measurements analysed on the dashboard)
--   4 etl_ tables       (load audit + data-quality results for monitoring)
-- =====================================================================

USE naro_dw;

-- ---------------------------------------------------------------------
-- 0. Drop old tables, children first (a table cannot be dropped while
--    another table still points to it with a foreign key)
-- ---------------------------------------------------------------------
DROP TABLE IF EXISTS fact_production;
DROP TABLE IF EXISTS fact_market_price;
DROP TABLE IF EXISTS fact_weather;
DROP TABLE IF EXISTS dim_farm;
DROP TABLE IF EXISTS dim_farmer;
DROP TABLE IF EXISTS dim_date;
DROP TABLE IF EXISTS dim_crop;
DROP TABLE IF EXISTS dim_district;
DROP TABLE IF EXISTS etl_load_audit;
DROP TABLE IF EXISTS etl_dq_summary;
DROP TABLE IF EXISTS etl_dq_log;
DROP TABLE IF EXISTS etl_sync_stats;

-- =====================================================================
-- DIMENSIONS
-- =====================================================================

-- District: the main slicer and the key for row-level security
CREATE TABLE dim_district (
    district_id         CHAR(4)       NOT NULL,
    district_name       VARCHAR(50)   NOT NULL,
    region              VARCHAR(30)   NOT NULL,
    centroid_latitude   DECIMAL(9,6)  NOT NULL,
    centroid_longitude  DECIMAL(9,6)  NOT NULL,
    CONSTRAINT pk_dim_district PRIMARY KEY (district_id),
    CONSTRAINT uq_district_name UNIQUE (district_name),
    CONSTRAINT ck_district_lat CHECK (centroid_latitude BETWEEN -1.5 AND 4.3),
    CONSTRAINT ck_district_lon CHECK (centroid_longitude BETWEEN 29.5 AND 35.1)
) ENGINE = InnoDB COMMENT = 'Districts served by NARO (5 in the pilot)';

-- Crop
CREATE TABLE dim_crop (
    crop_id          CHAR(4)      NOT NULL,
    crop_name        VARCHAR(50)  NOT NULL,
    crop_category    VARCHAR(30)  NOT NULL,
    production_unit  VARCHAR(10)  NOT NULL,
    CONSTRAINT pk_dim_crop PRIMARY KEY (crop_id),
    CONSTRAINT uq_crop_name UNIQUE (crop_name)
) ENGINE = InnoDB COMMENT = 'Crops tracked for production and market prices';

-- Calendar: one row per day, so prices and weather can be grouped by week, month, season
CREATE TABLE dim_date (
    date_key         INT          NOT NULL COMMENT 'YYYYMMDD, e.g. 20250315',
    full_date        DATE         NOT NULL,
    year             SMALLINT     NOT NULL,
    quarter          TINYINT      NOT NULL,
    month            TINYINT      NOT NULL,
    month_name       CHAR(3)      NOT NULL,
    month_label      CHAR(7)      NOT NULL COMMENT 'YYYY-MM',
    iso_week         TINYINT      NOT NULL,
    week_start_date  DATE         NOT NULL COMMENT 'Monday of the week',
    day_of_week      VARCHAR(9)   NOT NULL,
    season           CHAR(5)      NOT NULL COMMENT 'Jan-Jun = A, Jul-Dec = B (illustrative)',
    CONSTRAINT pk_dim_date PRIMARY KEY (date_key),
    CONSTRAINT uq_full_date UNIQUE (full_date),
    CONSTRAINT ck_month CHECK (month BETWEEN 1 AND 12),
    CONSTRAINT ck_quarter CHECK (quarter BETWEEN 1 AND 4)
) ENGINE = InnoDB COMMENT = 'Calendar dimension';

-- Farmer: NO names or phone numbers (privacy by design - they stay in the silver layer)
CREATE TABLE dim_farmer (
    farmer_id          CHAR(5)      NOT NULL,
    sex                VARCHAR(10)  NOT NULL,
    age_years          TINYINT UNSIGNED NULL,
    age_band           VARCHAR(10)  NOT NULL,
    district_id        CHAR(4)      NOT NULL,
    farmer_group       VARCHAR(100) NULL,
    registration_date  DATE         NULL,
    source_system      VARCHAR(20)  NOT NULL,
    has_phone_on_file  BOOLEAN      NOT NULL,
    CONSTRAINT pk_dim_farmer PRIMARY KEY (farmer_id),
    CONSTRAINT fk_farmer_district FOREIGN KEY (district_id) REFERENCES dim_district (district_id),
    CONSTRAINT ck_farmer_sex CHECK (sex IN ('Male', 'Female', 'Unknown')),
    CONSTRAINT ck_farmer_age CHECK (age_years IS NULL OR age_years BETWEEN 18 AND 100)
) ENGINE = InnoDB COMMENT = 'Registered farmers (pseudonymised)';

-- Farm, with its geospatial attributes merged in
CREATE TABLE dim_farm (
    farm_id                  VARCHAR(10)   NOT NULL,
    farmer_id                CHAR(5)       NOT NULL,
    district_id              CHAR(4)       NOT NULL,
    farm_area_ha             DECIMAL(6,2)  NOT NULL,
    farm_size_class          VARCHAR(20)   NOT NULL,
    land_tenure              VARCHAR(20)   NULL,
    farming_system           VARCHAR(20)   NULL,
    latitude                 DECIMAL(9,6)  NOT NULL,
    longitude                DECIMAL(9,6)  NOT NULL,
    soil_type                VARCHAR(20)   NULL,
    elevation_m              DECIMAL(6,1)  NULL,
    slope_class              VARCHAR(10)   NULL,
    km_from_district_centre  DECIMAL(6,1)  NULL,
    -- spatial point calculated by MySQL from longitude/latitude (x = longitude, y = latitude)
    location POINT GENERATED ALWAYS AS (POINT(longitude, latitude)) STORED NOT NULL,
    CONSTRAINT pk_dim_farm PRIMARY KEY (farm_id),
    CONSTRAINT fk_farm_farmer   FOREIGN KEY (farmer_id)   REFERENCES dim_farmer (farmer_id),
    CONSTRAINT fk_farm_district FOREIGN KEY (district_id) REFERENCES dim_district (district_id),
    CONSTRAINT ck_farm_area CHECK (farm_area_ha > 0 AND farm_area_ha <= 100),
    CONSTRAINT ck_farm_lat  CHECK (latitude  BETWEEN -1.5 AND 4.3),
    CONSTRAINT ck_farm_lon  CHECK (longitude BETWEEN 29.5 AND 35.1),
    SPATIAL INDEX sx_farm_location (location)
) ENGINE = InnoDB COMMENT = 'Farms with land and location attributes';

-- =====================================================================
-- FACTS
-- =====================================================================

-- Production: grain = one farm x one crop x one season
CREATE TABLE fact_production (
    production_record_id    VARCHAR(10)    NOT NULL,
    farm_id                 VARCHAR(10)    NOT NULL,
    farmer_id               CHAR(5)        NOT NULL,
    district_id             CHAR(4)        NOT NULL,
    crop_id                 CHAR(4)        NOT NULL,
    season                  CHAR(5)        NOT NULL COMMENT 'e.g. 2025A',
    season_year             SMALLINT       NOT NULL,
    season_half             CHAR(1)        NOT NULL,
    harvest_year            SMALLINT       NULL,
    area_planted_ha         DECIMAL(7,2)   NOT NULL,
    production_quantity_kg  DECIMAL(12,1)  NOT NULL,
    yield_kg_per_ha         DECIMAL(10,1)  NOT NULL,
    is_yield_outlier        BOOLEAN        NOT NULL DEFAULT FALSE,
    source_system           VARCHAR(30)    NOT NULL,
    CONSTRAINT pk_fact_production PRIMARY KEY (production_record_id),
    CONSTRAINT fk_prod_farm     FOREIGN KEY (farm_id)     REFERENCES dim_farm (farm_id),
    CONSTRAINT fk_prod_farmer   FOREIGN KEY (farmer_id)   REFERENCES dim_farmer (farmer_id),
    CONSTRAINT fk_prod_district FOREIGN KEY (district_id) REFERENCES dim_district (district_id),
    CONSTRAINT fk_prod_crop     FOREIGN KEY (crop_id)     REFERENCES dim_crop (crop_id),
    CONSTRAINT ck_prod_area  CHECK (area_planted_ha > 0),
    CONSTRAINT ck_prod_qty   CHECK (production_quantity_kg >= 0),
    CONSTRAINT ck_prod_half  CHECK (season_half IN ('A', 'B')),
    INDEX ix_prod_district_crop_season (district_id, crop_id, season)
) ENGINE = InnoDB COMMENT = 'Crop production and yield per farm and season';

-- Market price: grain = one district x one crop x one price date
CREATE TABLE fact_market_price (
    market_price_id     VARCHAR(10)    NOT NULL,
    date_key            INT            NOT NULL,
    district_id         CHAR(4)        NOT NULL,
    crop_id             CHAR(4)        NOT NULL,
    price_ugx_per_kg    DECIMAL(10,2)  NOT NULL,
    submitted_by        VARCHAR(30)    NOT NULL,
    submission_channel  VARCHAR(20)    NOT NULL,
    ingestion_path      VARCHAR(20)    NOT NULL,
    sync_delay_days     DECIMAL(6,2)   NULL COMMENT 'mobile sync only: capture to server arrival',
    is_price_outlier    BOOLEAN        NOT NULL DEFAULT FALSE,
    CONSTRAINT pk_fact_market_price PRIMARY KEY (market_price_id),
    CONSTRAINT uq_price_grain UNIQUE (district_id, crop_id, date_key),
    CONSTRAINT fk_price_date     FOREIGN KEY (date_key)    REFERENCES dim_date (date_key),
    CONSTRAINT fk_price_district FOREIGN KEY (district_id) REFERENCES dim_district (district_id),
    CONSTRAINT fk_price_crop     FOREIGN KEY (crop_id)     REFERENCES dim_crop (crop_id),
    CONSTRAINT ck_price_positive CHECK (price_ugx_per_kg > 0),
    INDEX ix_price_crop_date (crop_id, date_key)
) ENGINE = InnoDB COMMENT = 'Weekly market prices submitted by field officers';

-- Weather: grain = one district x one observation date
CREATE TABLE fact_weather (
    observation_id         VARCHAR(10)   NOT NULL,
    date_key               INT           NOT NULL,
    district_id            CHAR(4)       NOT NULL,
    temperature_c          DECIMAL(4,1)  NULL,
    rainfall_mm            DECIMAL(6,1)  NULL,
    relative_humidity_pct  DECIMAL(5,1)  NULL,
    wind_speed_kmh         DECIMAL(5,1)  NULL,
    CONSTRAINT pk_fact_weather PRIMARY KEY (observation_id),
    CONSTRAINT uq_weather_grain UNIQUE (district_id, date_key),
    CONSTRAINT fk_weather_date     FOREIGN KEY (date_key)    REFERENCES dim_date (date_key),
    CONSTRAINT fk_weather_district FOREIGN KEY (district_id) REFERENCES dim_district (district_id),
    CONSTRAINT ck_weather_temp CHECK (temperature_c IS NULL OR temperature_c BETWEEN -5 AND 45),
    CONSTRAINT ck_weather_rain CHECK (rainfall_mm IS NULL OR rainfall_mm >= 0),
    CONSTRAINT ck_weather_hum  CHECK (relative_humidity_pct IS NULL OR relative_humidity_pct BETWEEN 0 AND 100)
) ENGINE = InnoDB COMMENT = 'Weather observations per district';

-- =====================================================================
-- ETL MONITORING TABLES (feed the data-quality page of the dashboard)
-- =====================================================================

CREATE TABLE etl_load_audit (
    audit_id      INT AUTO_INCREMENT PRIMARY KEY,
    run_id        VARCHAR(40)  NOT NULL,
    table_name    VARCHAR(40)  NOT NULL,
    rows_in_file  INT          NOT NULL,
    rows_in_table INT          NOT NULL,
    status        VARCHAR(10)  NOT NULL,
    loaded_at     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE = InnoDB COMMENT = 'One row per table per load: proves file and table counts match';

CREATE TABLE etl_dq_summary (
    run_id            VARCHAR(40)  NOT NULL,
    table_name        VARCHAR(40)  NOT NULL,
    rows_received     INT          NOT NULL,
    rows_accepted     INT          NULL,
    rows_rejected     INT          NOT NULL,
    values_fixed      INT          NOT NULL,
    values_nullified  INT          NOT NULL,
    warnings          INT          NOT NULL,
    PRIMARY KEY (run_id, table_name)
) ENGINE = InnoDB COMMENT = 'Data-quality totals per table for the latest pipeline run';

CREATE TABLE etl_dq_log (
    dq_event_id  INT AUTO_INCREMENT PRIMARY KEY,
    run_id       VARCHAR(40)  NOT NULL,
    table_name   VARCHAR(40)  NOT NULL,
    record_id    VARCHAR(20)  NOT NULL,
    rule_id      VARCHAR(10)  NOT NULL,
    severity     VARCHAR(10)  NOT NULL,
    column_name  VARCHAR(40)  NULL,
    bad_value    VARCHAR(100) NULL,
    new_value    VARCHAR(100) NULL,
    message      VARCHAR(200) NOT NULL,
    logged_at    VARCHAR(30)  NOT NULL,
    INDEX ix_dq_rule (rule_id)
) ENGINE = InnoDB COMMENT = 'Every data-quality event from the latest pipeline run';

CREATE TABLE etl_sync_stats (
    district_id          CHAR(4)      NOT NULL PRIMARY KEY,
    records_captured     INT          NOT NULL,
    upload_attempts      INT          NOT NULL,
    network_failures     INT          NOT NULL,
    acks_lost            INT          NOT NULL,
    avg_sync_delay_days  DECIMAL(6,2) NULL,
    max_sync_delay_days  INT          NULL
) ENGINE = InnoDB COMMENT = 'Offline-sync delivery statistics by district';

-- Show what was created
SELECT table_name, table_comment
FROM information_schema.tables
WHERE table_schema = 'naro_dw'
ORDER BY table_name;
