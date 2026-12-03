CREATE TABLE public.category (
    category_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name VARCHAR(80) NOT NULL CHECK (btrim(name) <> ''),
    is_active BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE UNIQUE INDEX category_name_lower_idx ON public.category (lower(name));

CREATE TABLE public.item (
    item_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    owner_id BIGINT NOT NULL REFERENCES public.account (account_id) ON DELETE RESTRICT,
    category_id BIGINT NOT NULL REFERENCES public.category (category_id) ON DELETE RESTRICT,
    title VARCHAR(120) NOT NULL CHECK (btrim(title) <> ''),
    description TEXT NOT NULL CHECK (btrim(description) <> ''),
    condition VARCHAR(12) NOT NULL CHECK (condition IN ('new', 'good', 'fair', 'worn')),
    pickup_location VARCHAR(160) NOT NULL CHECK (btrim(pickup_location) <> ''),
    is_listed BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE INDEX item_owner_id_idx ON public.item (owner_id);
CREATE INDEX item_category_id_idx ON public.item (category_id);

CREATE FUNCTION public.check_item_catalog_rules()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = ''
AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.owner_id IS DISTINCT FROM OLD.owner_id THEN
        RAISE EXCEPTION 'An item cannot change owners.' USING ERRCODE = '23514';
    END IF;

    IF NEW.is_listed AND (TG_OP = 'INSERT' OR NOT OLD.is_listed
                        OR NEW.category_id IS DISTINCT FROM OLD.category_id) THEN
        PERFORM 1
        FROM public.category
        WHERE category_id = NEW.category_id AND is_active
        FOR SHARE;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'A listing needs an active category.' USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER item_catalog_rules_check
    BEFORE INSERT OR UPDATE OF owner_id, category_id, is_listed ON public.item
    FOR EACH ROW EXECUTE FUNCTION public.check_item_catalog_rules();

ALTER TABLE public.category ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.item ENABLE ROW LEVEL SECURITY;
