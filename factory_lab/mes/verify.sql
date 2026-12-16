-- Verify a completed Factory Lab run in a consistent, read-only snapshot.
-- HTTP 202 means queued. Wait for Broadway's batch flush before checking.
-- psql -X -U lab -d lab -v run_id=RUN_ID -v ticks=N -f /verify.sql
\set ON_ERROR_STOP on
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL lab.run_id = :'run_id';
SET LOCAL lab.ticks = :'ticks';

DO $verify$
DECLARE
    run_key text := current_setting('lab.run_id');
    ticks integer := current_setting('lab.ticks')::integer;
    expected bigint := 15::bigint * ticks;
    persisted bigint;
    unique_points bigint;
    invalid bigint;
    rejected bigint;
BEGIN
    IF btrim(run_key) = '' OR ticks < 1 THEN
        RAISE EXCEPTION 'Provide a nonempty run_id and positive ticks';
    END IF;

    -- A repeated measurement must not conceal a missing station or metric.
    SELECT count(*),
           count(DISTINCT ((meta->>'tick')::integer, equipment_id, metric_key)),
           count(*) FILTER (WHERE (
               (meta->>'tick')::integer BETWEEN 1 AND ticks
               AND equipment_id IN ('FEED-01', 'PRESS-02', 'PACK-03')
               AND metric_key IN ('temp', 'vibration', 'noise', 'power', 'anomaly_score')
               AND value IS NOT NULL
           ) IS NOT TRUE)
      INTO persisted, unique_points, invalid
      FROM equipment_measurements
     WHERE meta->>'run_id' = run_key;

    SELECT count(*) INTO rejected
      FROM ingest_dead_letters
     WHERE raw_payload->'meta'->>'run_id' = run_key;

    IF persisted <> expected OR unique_points <> expected OR invalid > 0 OR rejected > 0 THEN
        RAISE EXCEPTION 'run %: expected %, stored %, distinct %, invalid %, dead letters %',
            run_key, expected, persisted, unique_points, invalid, rejected;
    END IF;
    RAISE NOTICE 'PASS run %: % rows, % ticks, 3 stations, 5 metrics, no dead letters',
        run_key, persisted, ticks;
END;
$verify$;

SELECT equipment_id, count(*) AS stored,
       max(value) FILTER (WHERE metric_key = 'anomaly_score') AS peak_score,
       max(measured_at) AS latest_sample_utc
  FROM equipment_measurements
 WHERE meta->>'run_id' = :'run_id'
 GROUP BY equipment_id
 ORDER BY equipment_id;
COMMIT;
