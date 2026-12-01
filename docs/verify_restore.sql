-- Row counts of the ten project tables (NFR-07). Compare the output of the source and the
-- restored database; every count must match.
SELECT 'account' AS table_name, COUNT(*) AS row_count FROM public.account
UNION ALL SELECT 'contact_preference', COUNT(*) FROM public.contact_preference
UNION ALL SELECT 'category', COUNT(*) FROM public.category
UNION ALL SELECT 'item', COUNT(*) FROM public.item
UNION ALL SELECT 'availability_period', COUNT(*) FROM public.availability_period
UNION ALL SELECT 'borrow_request', COUNT(*) FROM public.borrow_request
UNION ALL SELECT 'loan', COUNT(*) FROM public.loan
UNION ALL SELECT 'loan_event', COUNT(*) FROM public.loan_event
UNION ALL SELECT 'review', COUNT(*) FROM public.review
UNION ALL SELECT 'notification', COUNT(*) FROM public.notification
ORDER BY table_name;
