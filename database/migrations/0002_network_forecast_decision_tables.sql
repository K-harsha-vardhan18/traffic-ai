-- Network topology, forecasts and signal decisions (project plan step 5).
-- traffic_forecasts and signal_decisions store canonical TrafficForecast and
-- SignalDecision v1.0.0 fields unchanged, plus storage-only audit columns.
-- Topology is keyed by network_id so generated networks of different sizes
-- (3 intersections, 10+ intersections) can coexist in one database.

CREATE TABLE intersections (
    network_id text NOT NULL
        CHECK (length(network_id) >= 1),
    intersection_id text NOT NULL
        CHECK (length(intersection_id) >= 1),
    signalized boolean NOT NULL,
    x_m double precision
        CHECK (x_m <> 'NaN'::double precision
               AND x_m <> 'Infinity'::double precision
               AND x_m <> '-Infinity'::double precision),
    y_m double precision
        CHECK (y_m <> 'NaN'::double precision
               AND y_m <> 'Infinity'::double precision
               AND y_m <> '-Infinity'::double precision),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (network_id, intersection_id)
);

-- Incoming lanes measured at an intersection.
CREATE TABLE lanes (
    network_id text NOT NULL,
    lane_id text NOT NULL
        CHECK (length(lane_id) >= 1),
    intersection_id text NOT NULL,
    edge_id text NOT NULL
        CHECK (length(edge_id) >= 1),
    lane_index integer NOT NULL
        CHECK (lane_index >= 0),
    length_m double precision NOT NULL
        CHECK (length_m > 0
               AND length_m <> 'NaN'::double precision
               AND length_m <> 'Infinity'::double precision),
    speed_limit_mps double precision NOT NULL
        CHECK (speed_limit_mps > 0
               AND speed_limit_mps <> 'NaN'::double precision
               AND speed_limit_mps <> 'Infinity'::double precision),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (network_id, lane_id),
    FOREIGN KEY (network_id, intersection_id)
        REFERENCES intersections (network_id, intersection_id) ON DELETE CASCADE,
    UNIQUE (network_id, edge_id, lane_index)
);

CREATE TABLE traffic_forecasts (
    forecast_id uuid PRIMARY KEY,
    run_id uuid NOT NULL
        REFERENCES simulation_runs(run_id) ON DELETE RESTRICT,
    schema_version text NOT NULL
        CHECK (schema_version = '1.0.0'),
    intersection_id text NOT NULL
        CHECK (length(intersection_id) >= 1),
    lane_id text NOT NULL
        CHECK (length(lane_id) >= 1),
    issued_at_simulation_time_s double precision NOT NULL
        CHECK (issued_at_simulation_time_s >= 0
               AND issued_at_simulation_time_s <> 'NaN'::double precision
               AND issued_at_simulation_time_s <> 'Infinity'::double precision),
    horizon_s double precision NOT NULL
        CHECK (horizon_s > 0
               AND horizon_s <> 'NaN'::double precision
               AND horizon_s <> 'Infinity'::double precision),
    predicted_queue_length_vehicles double precision NOT NULL
        CHECK (predicted_queue_length_vehicles >= 0
               AND predicted_queue_length_vehicles <> 'NaN'::double precision
               AND predicted_queue_length_vehicles <> 'Infinity'::double precision),
    model_version text NOT NULL
        CHECK (length(model_version) >= 1),
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT traffic_forecasts_natural_key
        UNIQUE (run_id, lane_id, issued_at_simulation_time_s, horizon_s, model_version)
);

CREATE INDEX traffic_forecasts_run_lane_issued_idx
    ON traffic_forecasts (run_id, lane_id, issued_at_simulation_time_s);

CREATE TABLE signal_decisions (
    decision_id uuid PRIMARY KEY,
    run_id uuid NOT NULL
        REFERENCES simulation_runs(run_id) ON DELETE RESTRICT,
    schema_version text NOT NULL
        CHECK (schema_version = '1.0.0'),
    intersection_id text NOT NULL
        CHECK (length(intersection_id) >= 1),
    effective_at_simulation_time_s double precision NOT NULL
        CHECK (effective_at_simulation_time_s >= 0
               AND effective_at_simulation_time_s <> 'NaN'::double precision
               AND effective_at_simulation_time_s <> 'Infinity'::double precision),
    phase_id text NOT NULL
        CHECK (length(phase_id) >= 1),
    duration_s double precision NOT NULL
        CHECK (duration_s > 0
               AND duration_s <> 'NaN'::double precision
               AND duration_s <> 'Infinity'::double precision),
    policy_version text NOT NULL
        CHECK (length(policy_version) >= 1),
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT signal_decisions_natural_key
        UNIQUE (run_id, intersection_id, effective_at_simulation_time_s, policy_version)
);

CREATE INDEX signal_decisions_run_intersection_time_idx
    ON signal_decisions (run_id, intersection_id, effective_at_simulation_time_s);
