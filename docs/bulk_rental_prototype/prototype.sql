-- Bulk rental prototype (docs/bulk_rental.md, Section 3). NOT a migration.
-- Apply it only to a scratch database that already has every file of supabase/migrations/,
-- never to the shared database. The real migration comes with the request-side pull request.

CREATE TABLE public.request_group (
    group_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY
);

CREATE TABLE public.request_group_member (
    request_id BIGINT PRIMARY KEY
        REFERENCES public.borrow_request (request_id) ON DELETE RESTRICT,
    group_id BIGINT NOT NULL
        REFERENCES public.request_group (group_id) ON DELETE RESTRICT
);

CREATE INDEX request_group_member_group_id_idx ON public.request_group_member (group_id);

-- Rules 1-4 of Section 3, checked for the touched group at commit time.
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

-- Membership rows never change once written.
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
