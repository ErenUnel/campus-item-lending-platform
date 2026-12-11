-- Paid rentals (remaining item 6). Owners may set an hourly price and, optionally, a cheaper
-- daily price on a listing; a listing without a price stays free. Payment itself is out of
-- scope: the price is settled between the two students at pickup.
--
-- Total price of a request:
--     full days x daily price + the remaining hours x hourly price, where the remaining hours
--     never cost more than one day. Without a daily price, a day costs 24 x the hourly price.
--
-- Each request stores its total price when it is submitted, so a later price change on the
-- listing does not change requests that already exist. The trigger below computes the total
-- in the database and ignores any value the application sends, so the stored price always
-- matches the listing and the time period.

ALTER TABLE public.item
    ADD COLUMN hourly_price NUMERIC(8, 2),
    ADD COLUMN daily_price NUMERIC(8, 2),
    ADD CONSTRAINT item_hourly_price_check CHECK (hourly_price > 0 AND hourly_price <= 10000),
    -- A daily price needs an hourly price and must not cost more than 24 hours.
    ADD CONSTRAINT item_daily_price_check CHECK (
        daily_price IS NULL
        OR (hourly_price IS NOT NULL AND daily_price > 0 AND daily_price <= hourly_price * 24)
    );

ALTER TABLE public.borrow_request
    ADD COLUMN total_price NUMERIC(12, 2),
    ADD CONSTRAINT borrow_request_total_price_check CHECK (total_price >= 0);

-- Price of a time period for the given rates; NULL for a free listing. Also used by the
-- application to show the expected price before a request is sent.
CREATE FUNCTION public.rental_price(
    p_hourly_price NUMERIC, p_daily_price NUMERIC, p_start_at TIMESTAMPTZ, p_end_at TIMESTAMPTZ
)
RETURNS NUMERIC
LANGUAGE sql
IMMUTABLE
SET search_path = ''
AS $$
    WITH rate AS (
        SELECT p_hourly_price AS hourly,
               COALESCE(p_daily_price, p_hourly_price * 24) AS daily,
               EXTRACT(EPOCH FROM (p_end_at - p_start_at)) / 3600 AS hours
    )
    SELECT CASE WHEN hourly IS NULL THEN NULL ELSE round(
               floor(hours / 24) * daily
               + LEAST((hours - floor(hours / 24) * 24) * hourly, daily),
               2)
           END
    FROM rate;
$$;

CREATE FUNCTION public.set_borrow_request_price()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = ''
AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF NEW.total_price IS DISTINCT FROM OLD.total_price THEN
            RAISE EXCEPTION 'The price of a request cannot change.' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;

    SELECT public.rental_price(i.hourly_price, i.daily_price, NEW.start_at, NEW.end_at)
    INTO NEW.total_price
    FROM public.item AS i
    WHERE i.item_id = NEW.item_id;
    RETURN NEW;
END;
$$;

CREATE TRIGGER borrow_request_price_set
    BEFORE INSERT OR UPDATE OF total_price ON public.borrow_request
    FOR EACH ROW EXECUTE FUNCTION public.set_borrow_request_price();
