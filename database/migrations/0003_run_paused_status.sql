-- SimulationRun 1.1.0 (decision 0005): adds the 'paused' status.
-- Existing rows keep schema_version '1.0.0'; readers return them as 1.1.0
-- (lossless, since 1.0.0 statuses are a subset). Constraint names are the
-- PostgreSQL defaults from 0001.
-- To revert: no row may be 'paused' or '1.1.0', then restore the 0001 checks.

ALTER TABLE simulation_runs
    DROP CONSTRAINT simulation_runs_schema_version_check,
    ADD CONSTRAINT simulation_runs_schema_version_check
        CHECK (schema_version IN ('1.0.0', '1.1.0')),
    DROP CONSTRAINT simulation_runs_status_check,
    ADD CONSTRAINT simulation_runs_status_check
        CHECK (status IN ('created', 'running', 'paused', 'completed', 'failed', 'cancelled')),
    -- A 1.0.0 row can never hold a status that 1.0.0 did not define.
    ADD CONSTRAINT simulation_runs_status_matches_version
        CHECK (schema_version = '1.1.0' OR status <> 'paused');
