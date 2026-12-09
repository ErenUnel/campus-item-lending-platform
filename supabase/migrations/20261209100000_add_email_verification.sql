-- TA feedback on Milestone 2 (FR-01):
--   1. Registration is confirmed with a code sent to the campus e-mail address.
--   2. Registering again with the e-mail of a closed account creates a new account_id, so the
--      e-mail is no longer a unique key of the whole table.
-- Apply after 20261207120000_unlist_items_in_inactive_categories.sql.

-- E-mail and student number identify at most one ACTIVE account. A closed account keeps its
-- values and history under its old account_id, and a new registration gets a new account_id.
ALTER TABLE public.account
    DROP CONSTRAINT account_email_key,
    DROP CONSTRAINT account_student_no_key;

CREATE UNIQUE INDEX account_active_email_key ON public.account (email) WHERE is_active;
CREATE UNIQUE INDEX account_active_student_no_key ON public.account (student_no) WHERE is_active;
-- Sign-in also looks for closed accounts with the e-mail, to say that the account is closed.
CREATE INDEX account_email_idx ON public.account (email);

-- A registration waiting for its e-mail code. The account row is created only when the code
-- is confirmed, so unconfirmed sign-ups never get an account_id, never hold an e-mail address
-- or student number, and are invisible to the rest of the application.
CREATE TABLE public.pending_registration (
    pending_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    student_no VARCHAR(16) NOT NULL,
    email VARCHAR(254) NOT NULL,
    full_name VARCHAR(120) NOT NULL,
    password_hash TEXT NOT NULL,
    contact_method VARCHAR(16) NOT NULL,
    -- Salted hash of the 6-digit code; the code itself is only in the e-mail.
    code_hash TEXT NOT NULL,
    failed_attempts SMALLINT NOT NULL DEFAULT 0,
    code_sent_at TIMESTAMPTZ NOT NULL DEFAULT statement_timestamp(),
    expires_at TIMESTAMPTZ NOT NULL,
    -- Codes sent to this e-mail address since window_started_at (limit per 24 hours).
    codes_sent SMALLINT NOT NULL DEFAULT 1,
    window_started_at TIMESTAMPTZ NOT NULL DEFAULT statement_timestamp(),

    -- One waiting registration per address: registering again replaces it.
    CONSTRAINT pending_registration_email_key UNIQUE (email),
    CONSTRAINT pending_registration_student_no_check CHECK (student_no ~ '^[0-9]+$'),
    CONSTRAINT pending_registration_email_check
        CHECK (email = lower(email) AND email LIKE '%@itu.edu.tr'),
    CONSTRAINT pending_registration_full_name_check CHECK (btrim(full_name) <> ''),
    CONSTRAINT pending_registration_contact_method_check
        CHECK (contact_method IN ('campus_email', 'at_pickup')),
    -- Same limits as services/accounts.py (5 wrong codes, 5 codes per 24 hours).
    CONSTRAINT pending_registration_failed_attempts_check CHECK (failed_attempts BETWEEN 0 AND 5),
    CONSTRAINT pending_registration_codes_sent_check CHECK (codes_sent BETWEEN 1 AND 5),
    CONSTRAINT pending_registration_expiry_check CHECK (expires_at > code_sent_at),
    CONSTRAINT pending_registration_window_check CHECK (window_started_at <= code_sent_at)
);

-- Flask connects directly to PostgreSQL. Leave Data API access disabled for this table.
ALTER TABLE public.pending_registration ENABLE ROW LEVEL SECURITY;
