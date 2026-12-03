-- Milestone 2, Section 6, Tables 5 and 6 (FR-05, FR-06, NFR-04).
-- Apply after public.account and public.item have been created and before public.loan:
-- loan and notification reference borrow_request.

-- Stop with a clear message when a required table is missing (migration order).
DO $$
DECLARE
    v_missing TEXT;
BEGIN
    SELECT string_agg(required.name, ', ' ORDER BY required.position)
    INTO v_missing
    FROM (VALUES (1, 'public.account'), (2, 'public.category'), (3, 'public.item'))
        AS required (position, name)
    WHERE to_regclass(required.name) IS NULL;

    IF v_missing IS NOT NULL THEN
        RAISE EXCEPTION 'Missing table(s): %. Apply the account migration and the category/item migration first.', v_missing
            USING HINT = 'Migration order: account, category/item, availability/request, loan, review/notification.';
    END IF;
END;
$$;

-- The exclusion constraint compares item_id (a BIGINT) with "=" inside a GiST index.
CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE TABLE public.availability_period (
    period_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- Deleting an item that was never requested also removes its windows.
    item_id BIGINT NOT NULL REFERENCES public.item (item_id) ON DELETE CASCADE,
    start_date DATE NOT NULL,  -- first available day
    end_date DATE NOT NULL,    -- last available day (inclusive)

    CONSTRAINT availability_period_dates_check CHECK (end_date >= start_date),
    -- Windows of the same item never overlap. Touching windows are merged by the application.
    CONSTRAINT availability_period_no_overlap EXCLUDE USING gist (
        item_id WITH =,
        daterange(start_date, end_date, '[]') WITH &&
    )
);

-- Date-range search (Q-03): find a window of the item that covers the requested dates.
CREATE INDEX availability_period_item_id_dates_idx
    ON public.availability_period (item_id, start_date, end_date);

CREATE TABLE public.borrow_request (
    request_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    item_id BIGINT NOT NULL REFERENCES public.item (item_id) ON DELETE RESTRICT,
    borrower_id BIGINT NOT NULL REFERENCES public.account (account_id) ON DELETE RESTRICT,
    start_date DATE NOT NULL,  -- first requested day
    end_date DATE NOT NULL,    -- due day
    status VARCHAR(12) NOT NULL DEFAULT 'pending',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_at TIMESTAMPTZ,

    CONSTRAINT borrow_request_dates_check CHECK (end_date >= start_date),
    CONSTRAINT borrow_request_status_check CHECK (
        status IN ('pending', 'withdrawn', 'accepted', 'rejected')
    ),
    -- Only the owner's decision (accepted or rejected) has a decision time.
    CONSTRAINT borrow_request_decided_at_check CHECK (
        (status IN ('accepted', 'rejected')) = (decided_at IS NOT NULL)
    ),
    CONSTRAINT borrow_request_decision_order_check CHECK (decided_at >= created_at)
);

-- Incoming requests and booking conflicts of one item; Q-03 overlap checks.
CREATE INDEX borrow_request_item_id_dates_idx
    ON public.borrow_request (item_id, start_date, end_date);
-- Outgoing requests of one borrower.
CREATE INDEX borrow_request_borrower_id_idx ON public.borrow_request (borrower_id);

-- A borrower cannot request their own item. Item, borrower and dates are fixed at submission,
-- and only a pending request can change its status (to withdrawn, accepted or rejected).
CREATE FUNCTION public.check_borrow_request_rules()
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

    IF (NEW.item_id, NEW.borrower_id, NEW.start_date, NEW.end_date, NEW.created_at)
       IS DISTINCT FROM
       (OLD.item_id, OLD.borrower_id, OLD.start_date, OLD.end_date, OLD.created_at) THEN
        RAISE EXCEPTION 'The item, borrower, dates and creation time of a request cannot change.'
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

-- Flask connects directly to PostgreSQL. Leave Data API access disabled for these tables.
ALTER TABLE public.availability_period ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.borrow_request ENABLE ROW LEVEL SECURITY;
