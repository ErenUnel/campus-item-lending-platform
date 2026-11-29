-- Milestone 2, Section 6, Tables 7 and 8 (FR-07, FR-08, NFR-03).
-- Apply after public.account and public.borrow_request have been created.
-- Acceptance and handover transactions write the loan state and its event together.

CREATE TABLE public.loan (
    loan_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    request_id BIGINT NOT NULL UNIQUE
        REFERENCES public.borrow_request (request_id) ON DELETE RESTRICT,
    status VARCHAR(20) NOT NULL DEFAULT 'awaiting_pickup',
    picked_up_at TIMESTAMPTZ,
    return_reported_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,

    CONSTRAINT loan_status_check CHECK (
        status IN ('awaiting_pickup', 'active', 'return_reported', 'completed', 'cancelled')
    ),
    CONSTRAINT loan_status_timestamps_check CHECK (
        (picked_up_at IS NOT NULL) = (status IN ('active', 'return_reported', 'completed'))
        AND (return_reported_at IS NOT NULL) = (status IN ('return_reported', 'completed'))
        AND (completed_at IS NOT NULL) = (status = 'completed')
    ),
    CONSTRAINT loan_timestamp_order_check CHECK (
        (return_reported_at IS NULL OR picked_up_at <= return_reported_at)
        AND (completed_at IS NULL OR return_reported_at <= completed_at)
    )
);

CREATE TABLE public.loan_event (
    event_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    loan_id BIGINT NOT NULL REFERENCES public.loan (loan_id) ON DELETE RESTRICT,
    actor_id BIGINT NOT NULL REFERENCES public.account (account_id) ON DELETE RESTRICT,
    to_status VARCHAR(20) NOT NULL,
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT loan_event_to_status_check CHECK (
        to_status IN ('awaiting_pickup', 'active', 'return_reported', 'completed', 'cancelled')
    )
);

CREATE INDEX loan_event_loan_id_occurred_at_idx
    ON public.loan_event (loan_id, occurred_at DESC, event_id DESC);

CREATE FUNCTION public.prevent_loan_event_changes()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = ''
AS $$
BEGIN
    RAISE EXCEPTION 'loan_event is append-only' USING ERRCODE = '55000';
END;
$$;

CREATE TRIGGER loan_event_append_only
    BEFORE UPDATE OR DELETE ON public.loan_event
    FOR EACH ROW EXECUTE FUNCTION public.prevent_loan_event_changes();

-- Flask connects directly to PostgreSQL. Leave Data API access disabled for these tables.
ALTER TABLE public.loan ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.loan_event ENABLE ROW LEVEL SECURITY;
