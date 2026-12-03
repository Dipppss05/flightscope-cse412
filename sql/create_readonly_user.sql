-- Read-only role used by the LLM agent's execute_sql tool.
-- Run once as the database owner:  psql -d flightscope -f sql/create_readonly_user.sql
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'flightscope_reader') THEN
        CREATE ROLE flightscope_reader LOGIN PASSWORD 'reader_pw';
    END IF;
END $$;

GRANT CONNECT ON DATABASE flightscope TO flightscope_reader;
GRANT USAGE ON SCHEMA public TO flightscope_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO flightscope_reader;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO flightscope_reader;
ALTER ROLE flightscope_reader SET default_transaction_read_only = on;
ALTER ROLE flightscope_reader SET statement_timeout = '5s';
