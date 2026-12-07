-- ============================================================================
-- HireMind AI - MySQL bootstrap for MySQL Workbench
--
-- Open MySQL Workbench, connect to the server that will host HireMind,
-- open this file (File > Open SQL Script) and execute it as an administrator
-- (root, or the cloud provider's admin user).
--
-- It creates the database, an application user and its grants. Nothing here
-- touches existing data: re-running it is safe.
--
-- BEFORE RUNNING: replace the password below with a long random value, e.g.
--   python3 -c "import secrets; print(secrets.token_urlsafe(32))"
-- Then put the same value into DATABASE_URL / Render environment settings.
-- ============================================================================

CREATE DATABASE IF NOT EXISTS `hiremind`
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_0900_ai_ci;

-- Application account used by Flask (SQLAlchemy -> PyMySQL).
CREATE USER IF NOT EXISTS 'hiremind_app'@'%' IDENTIFIED BY 'CHANGE_ME_STRONG_PASSWORD';

ALTER USER 'hiremind_app'@'%' IDENTIFIED BY 'CHANGE_ME_STRONG_PASSWORD';

-- Schema ownership for migrations (db upgrade) plus normal CRUD.
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, DROP, ALTER, INDEX, REFERENCES,
      CREATE TEMPORARY TABLES, LOCK TABLES
  ON `hiremind`.* TO 'hiremind_app'@'%';

-- Read-only account for exploring data in Workbench without write rights.
CREATE USER IF NOT EXISTS 'hiremind_readonly'@'%' IDENTIFIED BY 'CHANGE_ME_READONLY_PASSWORD';
ALTER USER 'hiremind_readonly'@'%' IDENTIFIED BY 'CHANGE_ME_READONLY_PASSWORD';
GRANT SELECT, SHOW VIEW, EXECUTE ON `hiremind`.* TO 'hiremind_readonly'@'%';

FLUSH PRIVILEGES;

-- Verification: both statements should succeed after the grants are applied.
SHOW DATABASES LIKE 'hiremind';
SELECT user, host FROM mysql.user WHERE user LIKE 'hiremind%';

-- Next step (from the project folder, with the project virtualenv active):
--   flask --app run.py db upgrade
--   flask --app run.py seed-questions
--   flask --app run.py db-check
