-- Supply psql variables run_id, target and rejected. Use a read-only snapshot.
\set ON_ERROR_STOP on
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL lab.run_id = :'run_id';
SET LOCAL lab.target = :'target';
SET LOCAL lab.rejected = :'rejected';

DO $verify$
DECLARE
    n integer := current_setting('lab.target')::integer;
    r integer := current_setting('lab.rejected')::integer;
    wo work_orders%ROWTYPE;
    op operations%ROWTYPE;
    result production_results%ROWTYPE;
    item items%ROWTYPE;
    defect defect_records%ROWTYPE;
    ids uuid[];
    actions text[] := ARRAY[
        'work_order.create', 'work_order.release', 'work_order.start', 'work_order.complete',
        'operation.create', 'operation.ready', 'operation.start', 'operation.complete',
        'production_result.create'
    ];
    events text[] := ARRAY['work_order.released', 'operation.started', 'operation.completed'];
    actual text[];
BEGIN
    -- STRICT fails on both missing and duplicated rows, including extra operations.
    SELECT * INTO STRICT wo FROM work_orders
     WHERE work_order_no = 'LAB-' || current_setting('lab.run_id');
    SELECT * INTO STRICT op FROM operations WHERE work_order_id = wo.id;
    SELECT * INTO STRICT item FROM items WHERE id = wo.item_id;
    SELECT * INTO STRICT result FROM production_results WHERE operation_id = op.id;
    IF wo.status <> 'completed' OR op.status <> 'completed'
       OR wo.planned_quantity <> n OR result.good_quantity <> n OR result.defect_quantity <> r THEN
        RAISE EXCEPTION 'Order %, expected % good and % rejected. Check statuses and counts.',
            wo.work_order_no, n, r;
    END IF;
    ids := ARRAY[wo.id, op.id, result.id];

    IF r > 0 THEN
        SELECT * INTO STRICT defect FROM defect_records WHERE production_result_id = result.id;
        IF defect.defect_code <> (CASE WHEN item.item_code LIKE 'LAB-STUDIO-%'
                                      THEN 'SIM_NG' ELSE 'VISION_NG' END)
           OR defect.quantity <> r THEN
            RAISE EXCEPTION 'Invalid defect record for result %', result.id;
        END IF;
        ids := array_append(ids, defect.id);
        actions := array_append(actions, 'defect.record');
        events := array_append(events, 'defect.recorded');
    ELSIF EXISTS (SELECT 1 FROM defect_records WHERE production_result_id = result.id) THEN
        RAISE EXCEPTION 'Unexpected defect for result %', result.id;
    END IF;

    SELECT array_agg(action::text ORDER BY action) INTO actual
      FROM audit_logs WHERE resource_id = ANY(ids) AND actor_id = 'factory-lab';
    IF actual IS DISTINCT FROM ARRAY(SELECT unnest(actions) ORDER BY 1) THEN
        RAISE EXCEPTION 'Unexpected audit trail %', actual;
    END IF;

    SELECT array_agg(event_type::text ORDER BY event_type) INTO actual
      FROM outbox_events WHERE aggregate_id = ANY(ids);
    IF actual IS DISTINCT FROM ARRAY(SELECT unnest(events) ORDER BY 1) THEN
        RAISE EXCEPTION 'Unexpected outbox events %', actual;
    END IF;

    RAISE NOTICE 'PASS %: % good, % rejected, 1 result (%), % audits, % events',
        wo.work_order_no, n, r, result.id, cardinality(actions), cardinality(events);
END;
$verify$;
COMMIT;
