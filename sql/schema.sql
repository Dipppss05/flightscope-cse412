-- FlightScope schema (CSE 412 Group 31) - same DDL as Phase 2
DROP TABLE IF EXISTS cancellation CASCADE;
DROP TABLE IF EXISTS delay        CASCADE;
DROP TABLE IF EXISTS flight       CASCADE;
DROP TABLE IF EXISTS aircraft     CASCADE;
DROP TABLE IF EXISTS airport      CASCADE;
DROP TABLE IF EXISTS airline      CASCADE;

CREATE TABLE airline (
    airline_id   SERIAL        PRIMARY KEY,
    iata_code    CHAR(2)       NOT NULL UNIQUE,
    icao_code    CHAR(3)       UNIQUE,
    name         VARCHAR(100)  NOT NULL,
    country      VARCHAR(60)   NOT NULL
);

CREATE TABLE airport (
    airport_id   SERIAL        PRIMARY KEY,
    iata_code    CHAR(3)       NOT NULL UNIQUE,
    name         VARCHAR(150)  NOT NULL,
    city         VARCHAR(80)   NOT NULL,
    country      VARCHAR(60)   NOT NULL,
    latitude     NUMERIC(9,6)  NOT NULL CHECK (latitude  BETWEEN  -90 AND  90),
    longitude    NUMERIC(9,6)  NOT NULL CHECK (longitude BETWEEN -180 AND 180),
    timezone     VARCHAR(50)   NOT NULL
);

CREATE TABLE aircraft (
    aircraft_id   SERIAL       PRIMARY KEY,
    tail_number   VARCHAR(10)  NOT NULL UNIQUE,
    model         VARCHAR(50)  NOT NULL,
    manufacturer  VARCHAR(50)  NOT NULL,
    capacity      SMALLINT     NOT NULL CHECK (capacity > 0),
    airline_id    INTEGER      NOT NULL
                  REFERENCES airline(airline_id)
                  ON UPDATE CASCADE ON DELETE RESTRICT
);

CREATE TABLE flight (
    flight_id            SERIAL       PRIMARY KEY,
    flight_number        VARCHAR(10)  NOT NULL,
    flight_date          DATE         NOT NULL,
    airline_id           INTEGER      NOT NULL
                         REFERENCES airline(airline_id)
                         ON UPDATE CASCADE ON DELETE RESTRICT,
    aircraft_id          INTEGER      NULL
                         REFERENCES aircraft(aircraft_id)
                         ON UPDATE CASCADE ON DELETE SET NULL,
    origin_airport_id    INTEGER      NOT NULL
                         REFERENCES airport(airport_id)
                         ON UPDATE CASCADE ON DELETE RESTRICT,
    dest_airport_id      INTEGER      NOT NULL
                         REFERENCES airport(airport_id)
                         ON UPDATE CASCADE ON DELETE RESTRICT,
    scheduled_departure  TIMESTAMPTZ  NOT NULL,
    scheduled_arrival    TIMESTAMPTZ  NOT NULL,
    actual_departure     TIMESTAMPTZ  NULL,
    actual_arrival       TIMESTAMPTZ  NULL,
    status               VARCHAR(15)  NOT NULL DEFAULT 'Scheduled'
                         CHECK (status IN ('Scheduled', 'On Time', 'Delayed',
                                           'Cancelled', 'Diverted')),
    CONSTRAINT chk_flight_diff_airports CHECK (origin_airport_id <> dest_airport_id),
    CONSTRAINT chk_flight_sched_order   CHECK (scheduled_arrival > scheduled_departure),
    CONSTRAINT chk_flight_actual_order  CHECK (actual_arrival IS NULL
                                               OR actual_departure IS NULL
                                               OR actual_arrival > actual_departure),
    CONSTRAINT uq_flight_per_day        UNIQUE (airline_id, flight_number, flight_date)
);

CREATE TABLE delay (
    delay_id        SERIAL       PRIMARY KEY,
    flight_id       INTEGER      NOT NULL
                    REFERENCES flight(flight_id)
                    ON UPDATE CASCADE ON DELETE CASCADE,
    delay_category  VARCHAR(20)  NOT NULL
                    CHECK (delay_category IN ('Carrier', 'Weather', 'NAS',
                                              'Security', 'Late Aircraft')),
    delay_minutes   INTEGER      NOT NULL CHECK (delay_minutes > 0),
    recorded_at     TIMESTAMPTZ  NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE cancellation (
    cancellation_id  SERIAL       PRIMARY KEY,
    flight_id        INTEGER      NOT NULL UNIQUE
                     REFERENCES flight(flight_id)
                     ON UPDATE CASCADE ON DELETE CASCADE,
    reason_code      CHAR(1)      NOT NULL
                     CHECK (reason_code IN ('A', 'B', 'C', 'D')),
    cancelled_at     TIMESTAMPTZ  NOT NULL
);

CREATE INDEX idx_flight_date        ON flight (flight_date);
CREATE INDEX idx_flight_airline     ON flight (airline_id);
CREATE INDEX idx_flight_route       ON flight (origin_airport_id, dest_airport_id);
CREATE INDEX idx_flight_dest        ON flight (dest_airport_id);
CREATE INDEX idx_flight_status      ON flight (status);
CREATE INDEX idx_aircraft_airline   ON aircraft (airline_id);
CREATE INDEX idx_delay_flight       ON delay (flight_id);
CREATE INDEX idx_delay_category     ON delay (delay_category);
