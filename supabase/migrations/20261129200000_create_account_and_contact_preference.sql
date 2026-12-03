-- Milestone 2, Section 6, Tables 1 and 2 (FR-01, FR-02).
-- First migration: every other table references public.account.

CREATE TABLE public.account (
    account_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    student_no VARCHAR(16) NOT NULL,
    email VARCHAR(254) NOT NULL,
    full_name VARCHAR(120) NOT NULL,
    -- Salted hash only (werkzeug.security); plain passwords are never stored.
    password_hash TEXT NOT NULL,
    role VARCHAR(12) NOT NULL DEFAULT 'student',
    is_active BOOLEAN NOT NULL DEFAULT TRUE,

    CONSTRAINT account_student_no_key UNIQUE (student_no),
    CONSTRAINT account_email_key UNIQUE (email),
    CONSTRAINT account_student_no_check CHECK (student_no ~ '^[0-9]+$'),
    CONSTRAINT account_email_check CHECK (email = lower(email) AND email LIKE '%@itu.edu.tr'),
    CONSTRAINT account_full_name_check CHECK (btrim(full_name) <> ''),
    CONSTRAINT account_role_check CHECK (role IN ('student', 'admin'))
);

-- 1:1 with account through a shared primary key.
CREATE TABLE public.contact_preference (
    account_id BIGINT PRIMARY KEY REFERENCES public.account (account_id) ON DELETE CASCADE,
    contact_method VARCHAR(16) NOT NULL DEFAULT 'at_pickup',

    CONSTRAINT contact_preference_contact_method_check
        CHECK (contact_method IN ('campus_email', 'at_pickup'))
);

-- Mandatory participation on both sides: at commit time every account must have a contact
-- preference. Registration inserts both rows in one transaction, so the check is deferred.
CREATE FUNCTION public.check_account_has_contact_preference()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = ''
AS $$
DECLARE
    v_account_id BIGINT := CASE WHEN TG_TABLE_NAME = 'account' THEN NEW.account_id
                                ELSE OLD.account_id END;
BEGIN
    IF EXISTS (SELECT 1 FROM public.account WHERE account_id = v_account_id)
       AND NOT EXISTS (
           SELECT 1 FROM public.contact_preference WHERE account_id = v_account_id
       ) THEN
        RAISE EXCEPTION 'Account % has no contact preference.', v_account_id
            USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;

CREATE CONSTRAINT TRIGGER account_contact_preference_required
    AFTER INSERT ON public.account
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION public.check_account_has_contact_preference();

-- Also re-checks the old account when a preference row is moved to another account.
CREATE CONSTRAINT TRIGGER contact_preference_not_removed
    AFTER DELETE OR UPDATE OF account_id ON public.contact_preference
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION public.check_account_has_contact_preference();

-- Admin account list filtered by status.
CREATE INDEX account_is_active_idx ON public.account (is_active);

-- Flask connects directly to PostgreSQL. Leave Data API access disabled for these tables.
ALTER TABLE public.account ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.contact_preference ENABLE ROW LEVEL SECURITY;
