-- Bulk rental, request side (docs/bulk_rental.md, Sections 2 and 3).
-- A request group is a set of ordinary borrow_request rows that a borrower sends together:
-- 2 to 10 listings of one owner for one time period. borrow_request itself does not change, so
-- single requests, the price trigger and the queries Q-01 to Q-05 keep working as before.

-- One row per group. The group's borrower, owner, time period and status are not stored here:
-- they are the (identical) values of its member requests, checked by the trigger below.
CREATE TABLE public.request_group (
    group_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY
);

-- Which requests belong to which group. A request belongs to at most one group.
CREATE TABLE public.request_group_member (
    request_id BIGINT PRIMARY KEY
        REFERENCES public.borrow_request (request_id) ON DELETE RESTRICT,
    group_id BIGINT NOT NULL
        REFERENCES public.request_group (group_id) ON DELETE RESTRICT
);

CREATE INDEX request_group_member_group_id_idx ON public.request_group_member (group_id);

-- Rules 1-4, checked for the touched group at commit time:
--   1. 2 to 10 member requests;
--   2. one borrower, one owner, one time period and one creation time;
--   3. one status and one decision time, so a group is always decided as a whole;
--   4. a different listing for every member.
-- The rules do not require 'pending' or now(), so seeds can insert historical groups.
CREATE FUNCTION public.check_request_group()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = ''
AS $$
DECLARE
    v_group_id BIGINT;
    v RECORD;
BEGIN
    IF TG_TABLE_NAME IN ('request_group', 'request_group_member') THEN
        v_group_id := NEW.group_id;
    ELSE
        SELECT m.group_id INTO v_group_id
        FROM public.request_group_member AS m
        WHERE m.request_id = NEW.request_id;
    END IF;

    IF v_group_id IS NULL THEN
        RETURN NULL;  -- a single request: nothing to check
    END IF;

    SELECT count(*) AS members,
           count(DISTINCT br.item_id) AS listings,
           count(DISTINCT br.borrower_id) AS borrowers,
           count(DISTINCT i.owner_id) AS owners,
           count(DISTINCT (br.start_at, br.end_at, br.created_at)) AS periods,
           count(DISTINCT br.status) AS statuses,
           count(DISTINCT br.decided_at)
               + max(CASE WHEN br.decided_at IS NULL THEN 1 ELSE 0 END) AS decisions
    INTO v
    FROM public.request_group_member AS m
    JOIN public.borrow_request AS br ON br.request_id = m.request_id
    JOIN public.item AS i ON i.item_id = br.item_id
    WHERE m.group_id = v_group_id;

    IF v.members NOT BETWEEN 2 AND 10 THEN                         -- rule 1
        RAISE EXCEPTION 'Request group % must have 2 to 10 requests.', v_group_id
            USING ERRCODE = '23514';
    END IF;
    IF v.borrowers <> 1 OR v.owners <> 1 OR v.periods <> 1 THEN     -- rule 2
        RAISE EXCEPTION 'The requests of group % must share borrower, owner, period and creation time.',
            v_group_id USING ERRCODE = '23514';
    END IF;
    IF v.statuses <> 1 OR v.decisions <> 1 THEN                     -- rule 3
        RAISE EXCEPTION 'The requests of group % must share status and decision time.', v_group_id
            USING ERRCODE = '23514';
    END IF;
    IF v.listings <> v.members THEN                                 -- rule 4
        RAISE EXCEPTION 'Request group % contains the same listing more than once.', v_group_id
            USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;

CREATE CONSTRAINT TRIGGER request_group_rules
    AFTER INSERT ON public.request_group
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION public.check_request_group();

CREATE CONSTRAINT TRIGGER request_group_member_rules
    AFTER INSERT ON public.request_group_member
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION public.check_request_group();

CREATE CONSTRAINT TRIGGER borrow_request_group_rules
    AFTER UPDATE OF status, decided_at ON public.borrow_request
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION public.check_request_group();

-- Membership rows never change once written, like loan_event.
CREATE FUNCTION public.forbid_request_group_member_change()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = ''
AS $$
BEGIN
    RAISE EXCEPTION 'Group membership cannot change.' USING ERRCODE = '23514';
END;
$$;

CREATE TRIGGER request_group_member_fixed
    BEFORE UPDATE OR DELETE ON public.request_group_member
    FOR EACH ROW EXECUTE FUNCTION public.forbid_request_group_member_change();

-- Flask connects directly to PostgreSQL. Leave Data API access disabled for these tables.
ALTER TABLE public.request_group ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.request_group_member ENABLE ROW LEVEL SECURITY;
