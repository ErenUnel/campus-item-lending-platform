ALTER TABLE public.item
    ADD COLUMN unlisted_by_admin BOOLEAN NOT NULL DEFAULT FALSE,
    ADD CONSTRAINT item_admin_unlisted_hidden_check
        CHECK (NOT unlisted_by_admin OR NOT is_listed);
