CREATE FUNCTION public.unlist_items_on_category_deactivation()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = ''
AS $$
BEGIN
    -- Listing edits and borrow acceptance can already hold an item lock
    -- while waiting for the category. Abort this update if an item is busy.
    PERFORM 1
    FROM public.item
    WHERE category_id = NEW.category_id AND is_listed
    FOR NO KEY UPDATE NOWAIT;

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
