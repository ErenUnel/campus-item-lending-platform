CREATE FUNCTION public.unlist_items_on_category_deactivation()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = ''
AS $$
BEGIN
    UPDATE public.item
    SET is_listed = FALSE
    WHERE category_id = NEW.category_id AND is_listed;

    RETURN NEW;
END;
$$;

CREATE TRIGGER category_deactivation_unlists_items
    AFTER UPDATE OF is_active ON public.category
    FOR EACH ROW
    WHEN (OLD.is_active AND NOT NEW.is_active)
    EXECUTE FUNCTION public.unlist_items_on_category_deactivation();

-- Repair listings in categories that were deactivated before this trigger existed.
UPDATE public.item AS i
SET is_listed = FALSE
FROM public.category AS c
WHERE i.category_id = c.category_id AND NOT c.is_active AND i.is_listed;
