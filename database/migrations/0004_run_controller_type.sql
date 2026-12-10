-- SimulationRun 1.2.0 (decision 0008): every run records its controller.
-- Existing rows get 'fixed_time': it was the only registered controller before 1.2.0,
-- so this is exact, not a guess. Rows keep their schema_version until their status next
-- changes (status updates write the current version).

ALTER TABLE simulation_runs
    ADD COLUMN controller_type text NOT NULL DEFAULT 'fixed_time'
        CHECK (length(controller_type) >= 1),
    DROP CONSTRAINT simulation_runs_schema_version_check,
    ADD CONSTRAINT simulation_runs_schema_version_check
        CHECK (schema_version IN ('1.0.0', '1.1.0', '1.2.0')),
    -- 'paused' exists from 1.1.0 on (decision 0005).
    DROP CONSTRAINT simulation_runs_status_matches_version,
    ADD CONSTRAINT simulation_runs_status_matches_version
        CHECK (schema_version <> '1.0.0' OR status <> 'paused');

-- New rows must say which controller they use.
ALTER TABLE simulation_runs ALTER COLUMN controller_type DROP DEFAULT;
