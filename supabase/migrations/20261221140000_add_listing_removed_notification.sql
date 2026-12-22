-- When an owner removes a listing or an administrator unlists it, its pending requests are
-- rejected (repositories/catalog.py, reject_pending_requests). The borrower gets this kind of
-- notification instead of a plain 'rejected', so they know the owner did not turn the request
-- down: the listing is gone. It is also sent for requests whose period has already ended, so
-- no request of a removed listing stays pending.
ALTER TABLE public.notification DROP CONSTRAINT notification_kind_check;
ALTER TABLE public.notification ADD CONSTRAINT notification_kind_check CHECK (
    kind IN ('accepted', 'rejected', 'listing_removed', 'pickup', 'return_reported', 'returned',
             'cancelled')
);
