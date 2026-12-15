-- TrafficForecast 2.0.0 (decision 0017): expected, low and high arrivals instead of a queue length.
-- Nothing wrote to traffic_forecasts before this version. If there are rows after all, adding the
-- required columns fails and the migration is rolled back, so no forecast is lost.

ALTER TABLE traffic_forecasts
    ADD COLUMN expected_vehicles double precision NOT NULL
        CHECK (expected_vehicles >= 0
               AND expected_vehicles <> 'NaN'::double precision
               AND expected_vehicles <> 'Infinity'::double precision),
    ADD COLUMN low_vehicles double precision NOT NULL
        CHECK (low_vehicles >= 0),
    ADD COLUMN high_vehicles double precision NOT NULL
        CHECK (high_vehicles <> 'NaN'::double precision
               AND high_vehicles <> 'Infinity'::double precision),
    ADD COLUMN range_percent double precision NOT NULL
        CHECK (range_percent > 0 AND range_percent <= 100),
    ADD CONSTRAINT traffic_forecasts_range_order
        CHECK (low_vehicles <= expected_vehicles AND expected_vehicles <= high_vehicles),
    DROP COLUMN predicted_queue_length_vehicles,
    DROP CONSTRAINT traffic_forecasts_schema_version_check,
    ADD CONSTRAINT traffic_forecasts_schema_version_check
        CHECK (schema_version = '2.0.0');
