-- Milestone 2, Section 6, Tables 9 and 10 (FR-09, FR-10).
-- Apply after public.account, public.item, public.borrow_request and public.loan have been created.

CREATE TABLE public.review (
    review_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    loan_id BIGINT NOT NULL REFERENCES public.loan (loan_id) ON DELETE RESTRICT,
    author_id BIGINT NOT NULL REFERENCES public.account (account_id) ON DELETE RESTRICT,
    rating SMALLINT NOT NULL,
    comment TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT review_rating_check CHECK (rating BETWEEN 1 AND 5),
    -- One review per participant per loan, so at most two reviews per loan.
    CONSTRAINT review_loan_id_author_id_key UNIQUE (loan_id, author_id)
);

-- The reviewed person is not stored: it is the other participant, derived through
-- loan -> borrow_request -> item. This trigger keeps the author a participant of a completed loan.
CREATE FUNCTION public.check_review_loan_participant()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = ''
AS $$
DECLARE
    v_status VARCHAR(20);
    v_owner_id BIGINT;
    v_borrower_id BIGINT;
BEGIN
    SELECT l.status, i.owner_id, br.borrower_id
    INTO v_status, v_owner_id, v_borrower_id
    FROM public.loan AS l
    JOIN public.borrow_request AS br ON br.request_id = l.request_id
    JOIN public.item AS i ON i.item_id = br.item_id
    WHERE l.loan_id = NEW.loan_id;

    IF v_status IS DISTINCT FROM 'completed' THEN
        RAISE EXCEPTION 'A review requires a completed loan.' USING ERRCODE = '23514';
    END IF;
    IF NEW.author_id NOT IN (v_owner_id, v_borrower_id) THEN
        RAISE EXCEPTION 'The review author must be a participant of the loan.' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER review_loan_participant_check
    BEFORE INSERT OR UPDATE OF loan_id, author_id ON public.review
    FOR EACH ROW EXECUTE FUNCTION public.check_review_loan_participant();

CREATE INDEX review_author_id_idx ON public.review (author_id);

CREATE TABLE public.notification (
    notification_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    recipient_id BIGINT NOT NULL REFERENCES public.account (account_id) ON DELETE CASCADE,
    -- A request identifies its loan when one exists, so no separate loan FK is needed.
    request_id BIGINT NOT NULL REFERENCES public.borrow_request (request_id) ON DELETE CASCADE,
    kind VARCHAR(20) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    read_at TIMESTAMPTZ,

    CONSTRAINT notification_kind_check CHECK (
        kind IN ('accepted', 'rejected', 'pickup', 'return_reported', 'returned', 'cancelled')
    ),
    CONSTRAINT notification_read_at_check CHECK (read_at IS NULL OR read_at >= created_at)
);

-- Inbox page (newest first) and the unread count in the navigation bar.
CREATE INDEX notification_recipient_id_created_at_idx
    ON public.notification (recipient_id, created_at DESC, notification_id DESC);
CREATE INDEX notification_recipient_id_unread_idx
    ON public.notification (recipient_id) WHERE read_at IS NULL;

-- Flask connects directly to PostgreSQL. Leave Data API access disabled for these tables.
ALTER TABLE public.review ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.notification ENABLE ROW LEVEL SECURITY;
