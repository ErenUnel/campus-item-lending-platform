-- Upgrade availability_period and borrow_request from inclusive DATE ranges to
-- half-open [start_at, end_at) TIMESTAMPTZ ranges with minute precision (HH:MM).
-- Existing date-based rows are migrated without data loss in Europe/Istanbul time:
--   start_at = start_date 00:00 Europe/Istanbul
--   end_at   = (end_date + 1) 00:00 Europe/Istanbul

DO $$
DECLARE
    v_missing TEXT;
BEGIN
    SELECT string_agg(required.name, ', ' ORDER BY required.position)
    INTO v_missing
    FROM (VALUES (1, 'public.availability_period'), (2, 'public.borrow_request'))
        AS required (position, name)
    WHERE to_regclass(required.name) IS NULL;

    IF v_missing IS NOT NULL THEN
        RAISE EXCEPTION 'Missing table(s): %. Apply the earlier migrations first.', v_missing;
    END IF;
END;
$$;

CREATE EXTENSION IF NOT EXISTS btree_gist;

-- ------------------------------------------------------------------ availability_period
ALTER TABLE public.availability_period
    ADD COLUMN start_at TIMESTAMPTZ,
    ADD COLUMN end_at TIMESTAMPTZ;

UPDATE public.availability_period
SET start_at = (start_date::timestamp AT TIME ZONE 'Europe/Istanbul'),
    end_at = ((end_date + 1)::timestamp AT TIME ZONE 'Europe/Istanbul');

ALTER TABLE public.availability_period
    ALTER COLUMN start_at SET NOT NULL,
    ALTER COLUMN end_at SET NOT NULL,
    DROP CONSTRAINT availability_period_dates_check,
    DROP CONSTRAINT availability_period_no_overlap,
    DROP COLUMN start_date,
    DROP COLUMN end_date,
    ADD CONSTRAINT availability_period_times_check CHECK (end_at > start_at),
    ADD CONSTRAINT availability_period_minute_precision_check CHECK (
        EXTRACT(SECOND FROM (start_at AT TIME ZONE 'UTC')) = 0
        AND EXTRACT(SECOND FROM (end_at AT TIME ZONE 'UTC')) = 0
    ),
    -- Half-open [start_at, end_at): touching windows such as [09:00, 12:00) and
    -- [12:00, 15:00) do not overlap and stay stored as separate rows.
    ADD CONSTRAINT availability_period_no_overlap EXCLUDE USING gist (
        item_id WITH =,
        tstzrange(start_at, end_at, '[)') WITH &&
    );

DROP INDEX IF EXISTS public.availability_period_item_id_dates_idx;
CREATE INDEX availability_period_item_id_times_idx
    ON public.availability_period (item_id, start_at, end_at);

-- ------------------------------------------------------------------ borrow_request
-- Drop the immutability trigger before backfilling and replacing the date columns.
DROP TRIGGER IF EXISTS borrow_request_rules_check ON public.borrow_request;

ALTER TABLE public.borrow_request
    ADD COLUMN start_at TIMESTAMPTZ,
    ADD COLUMN end_at TIMESTAMPTZ;

UPDATE public.borrow_request
SET start_at = (start_date::timestamp AT TIME ZONE 'Europe/Istanbul'),
    end_at = ((end_date + 1)::timestamp AT TIME ZONE 'Europe/Istanbul');

ALTER TABLE public.borrow_request
    ALTER COLUMN start_at SET NOT NULL,
    ALTER COLUMN end_at SET NOT NULL,
    DROP CONSTRAINT borrow_request_dates_check,
    DROP COLUMN start_date,
    DROP COLUMN end_date,
    ADD CONSTRAINT borrow_request_times_check CHECK (end_at > start_at),
    ADD CONSTRAINT borrow_request_minute_precision_check CHECK (
        EXTRACT(SECOND FROM (start_at AT TIME ZONE 'UTC')) = 0
        AND EXTRACT(SECOND FROM (end_at AT TIME ZONE 'UTC')) = 0
    );

DROP INDEX IF EXISTS public.borrow_request_item_id_dates_idx;
CREATE INDEX borrow_request_item_id_times_idx
    ON public.borrow_request (item_id, start_at, end_at);

-- Keep the item, borrower, time period and creation time fixed once submitted,
-- and allow status transitions only from pending.
CREATE OR REPLACE FUNCTION public.check_borrow_request_rules()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = ''
AS $$
DECLARE
    v_owner_id BIGINT;
BEGIN
    IF TG_OP = 'INSERT' THEN
        SELECT i.owner_id INTO v_owner_id
        FROM public.item AS i
        WHERE i.item_id = NEW.item_id;

        IF NEW.borrower_id = v_owner_id THEN
            RAISE EXCEPTION 'A borrower cannot request their own item.' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;

    IF (NEW.item_id, NEW.borrower_id, NEW.start_at, NEW.end_at, NEW.created_at)
       IS DISTINCT FROM
       (OLD.item_id, OLD.borrower_id, OLD.start_at, OLD.end_at, OLD.created_at) THEN
        RAISE EXCEPTION 'The item, borrower, time period and creation time of a request cannot change.'
            USING ERRCODE = '23514';
    END IF;
    IF OLD.status <> 'pending'
       AND (NEW.status, NEW.decided_at) IS DISTINCT FROM (OLD.status, OLD.decided_at) THEN
        RAISE EXCEPTION 'Request % is already %.', OLD.request_id, OLD.status
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER borrow_request_rules_check
    BEFORE INSERT OR UPDATE ON public.borrow_request
    FOR EACH ROW EXECUTE FUNCTION public.check_borrow_request_rules();
