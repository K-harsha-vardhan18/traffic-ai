-- Canonical persistence for TrafficObservation and SimulationRun v1.0.0.
-- Wire payloads remain authoritative; these tables add storage-only audit columns
-- and database-enforced domain invariants.

CREATE TABLE simulation_runs (
    run_id uuid PRIMARY KEY,
    schema_version text NOT NULL
        CHECK (schema_version = '1.0.0'),
    scenario_id text NOT NULL
        CHECK (length(scenario_id) >= 1),
    seed bigint NOT NULL
        CHECK (seed >= 0),
    duration_s double precision NOT NULL
        CHECK (duration_s > 0
               AND duration_s <> 'NaN'::double precision
               AND duration_s <> 'Infinity'::double precision),
    step_length_s double precision NOT NULL
        CHECK (step_length_s > 0
               AND step_length_s <> 'NaN'::double precision
               AND step_length_s <> 'Infinity'::double precision),
    status text NOT NULL
        CHECK (status IN ('created', 'running', 'completed', 'failed', 'cancelled')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT simulation_runs_step_within_duration
        CHECK (step_length_s <= duration_s)
);

CREATE TABLE traffic_observations (
    observation_id uuid PRIMARY KEY,
    run_id uuid NOT NULL
        REFERENCES simulation_runs(run_id) ON DELETE RESTRICT,
    schema_version text NOT NULL
        CHECK (schema_version = '1.0.0'),
    intersection_id text NOT NULL
        CHECK (length(intersection_id) >= 1),
    lane_id text NOT NULL
        CHECK (length(lane_id) >= 1),
    simulation_time_s double precision NOT NULL
        CHECK (simulation_time_s >= 0
               AND simulation_time_s <> 'NaN'::double precision
               AND simulation_time_s <> 'Infinity'::double precision),
    interval_s double precision NOT NULL
        CHECK (interval_s > 0
               AND interval_s <> 'NaN'::double precision
               AND interval_s <> 'Infinity'::double precision),
    vehicle_count integer NOT NULL
        CHECK (vehicle_count >= 0),
    queue_length_vehicles integer NOT NULL
        CHECK (queue_length_vehicles >= 0),
    mean_speed_mps double precision NOT NULL
        CHECK (mean_speed_mps >= 0
               AND mean_speed_mps <> 'NaN'::double precision
               AND mean_speed_mps <> 'Infinity'::double precision),
    ingested_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT traffic_observations_queue_le_vehicles
        CHECK (queue_length_vehicles <= vehicle_count),
    CONSTRAINT traffic_observations_empty_lane_speed
        CHECK (vehicle_count > 0 OR mean_speed_mps = 0),
    CONSTRAINT traffic_observations_run_lane_time_key
        UNIQUE (run_id, lane_id, simulation_time_s)
);

CREATE INDEX traffic_observations_run_time_idx
    ON traffic_observations (run_id, simulation_time_s);

CREATE INDEX traffic_observations_run_intersection_time_idx
    ON traffic_observations (run_id, intersection_id, simulation_time_s);

CREATE INDEX simulation_runs_status_created_idx
    ON simulation_runs (status, created_at DESC);

-- Non-contract sidecar for Module 1 metadata/summary artifacts. It is never
-- returned as a SimulationRun or TrafficObservation payload.
CREATE TABLE simulation_run_metadata (
    run_id uuid PRIMARY KEY
        REFERENCES simulation_runs(run_id) ON DELETE CASCADE,
    source text NOT NULL,
    payload jsonb NOT NULL,
    imported_at timestamptz NOT NULL DEFAULT now()
);
