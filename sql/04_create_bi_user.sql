-- =====================================================================
-- NARO Agricultural Data Platform - Milestone 3
-- 04_create_bi_user.sql : a READ-ONLY login for Power BI
--
-- Run ONCE using the ROOT connection ("Local instance MYSQL96"),
-- because only root can create users.
--
-- Why: Power BI only needs to read. Giving it SELECT and nothing else
-- means a leaked dashboard password cannot change or delete data
-- (principle of least privilege - report section f).
--
--   naro_etl  -> loads data      (ALL privileges on naro_dw)
--   naro_bi   -> reads for reports (SELECT only on naro_dw)
-- =====================================================================

CREATE USER IF NOT EXISTS 'naro_bi'@'localhost' IDENTIFIED BY 'ReadOnlyBI2026!';
GRANT SELECT ON naro_dw.* TO 'naro_bi'@'localhost';
FLUSH PRIVILEGES;

-- Check: expected "GRANT SELECT ON `naro_dw`.* TO `naro_bi`@`localhost`"
SHOW GRANTS FOR 'naro_bi'@'localhost';
