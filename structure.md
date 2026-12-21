# Campus Item Lending Platform

BBF 302E Database Systems – Term Project (Fall 2026) · Team **AstonVilla**

A Flask web application where university students lend and borrow items (calculators, textbooks, lab equipment, sports gear) free of charge. Owners list items with availability dates, borrowers send requests, and accepted requests become loans whose pickup and return are tracked. Users can review each other after a loan and receive in-app notifications; admins manage categories, accounts and overdue loans.

## Tech stack
- Python / Flask with Jinja templates
- PostgreSQL (raw, parameterized SQL — no ORM)
- psycopg driver

## Project Structure

The Flask application has three layers. New features use the same directories as they are added.

```text
campus-item-lending-platform/
├── app.py                      # Create the Flask app and register blueprints
├── csrf.py                     # Generate and verify session-bound form tokens
├── db.py                       # Open PostgreSQL connections and manage transactions
├── routes/                     # Handle HTTP requests, sessions, and responses
│   └── loans.py
├── services/                   # Apply business rules and coordinate database operations
│   └── loans.py
├── repositories/               # Execute parameterized raw SQL
│   ├── loans.py
│   └── loan_notifications.py
├── templates/                 # Shared layout, error page, and feature templates
│   ├── base.html
│   ├── error.html
│   └── loans/
├── static/
│   └── site.css
├── sql/
│   └── queries/                # Standalone queries called by repositories
│       └── q04_overdue_loans.sql
├── supabase/
│   └── migrations/             # Versioned PostgreSQL schema changes
│       └── 20261129205600_create_loan_and_loan_event.sql
├── seeds/                      # Sample data scripts (python -m seeds.<name>)
├── benchmarks/                 # Performance measurements (NFR-04)
└── requirements.txt            # Python dependencies
```

A request goes from its route to a service, which uses repositories to read or write PostgreSQL.
`app.py` connects the layers and passes in dependencies such as the transaction manager.

### Browser Routes and Forms

- Use `GET` routes to render Jinja pages. Put feature templates under `templates/<feature>/`
  and extend `base.html`. Use `url_for()` for links and form actions.
- Submit changes with `<form method="post">`. Give edit and delete actions their own POST
  routes. Every state-changing form includes
  `<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">`.
  Call `validate_csrf_token()` from `csrf.py` before processing the form. This applies to
  sign-in and registration forms too.
- Read form fields from `request.form` and validate the inputs and permissions on the server.
  After a successful commit, use `redirect(url_for(...), code=303)` so the browser loads a
  fresh GET page. Use `flash()` for feedback on that page.
- Protected pages read the signed Flask session's `account_id`. The sign-in flow sets it
  to the authenticated account's integer ID. Clear the session on sign-in and sign-out so
  the next rendered form gets a fresh CSRF token for that session.

### File Naming

Use `snake_case` for Python module names. Keep the same feature name in `routes/`,
`services/`, and `repositories/` where that feature needs a file. Place standalone
queries in `sql/queries/` with the Milestone 2 query ID as a prefix. Name Supabase
migrations with a `YYYYMMDDHHMMSS_` prefix and use the Milestone 2 table names.
Choose migration timestamps so referenced tables are created before their foreign keys.

| Owner | Python module names | Query file | Migration file |
|---|---|---|---|
| Eren Ünel (in the repo) | `accounts.py` | `q01_account_loan_history.sql` | `20261129200000_create_account_and_contact_preference.sql`, `20261209100000_add_email_verification.sql`, `20261221120000_add_phone_contact_preference.sql` |
| Mert Alma (in the repo) | `catalog.py` | `q02_category_demand.sql` | `20261129201000_create_category_and_item.sql`, `20261211100000_add_hourly_price.sql`, `20261221130000_add_borrow_request_created_at_index.sql`, `20261221140000_add_listing_removed_notification.sql` |
| İsmail Köylü (in the repo) | `availability.py`, `borrow_requests.py` | `q03_available_items.sql` | `20261129202000_create_availability_period_and_borrow_request.sql`, `20261221090000_add_request_groups.sql` |
| Cemşah Aksünger (in the repo) | `loans.py`, `repositories/loan_notifications.py` | `q04_overdue_loans.sql` | `20261129205600_create_loan_and_loan_event.sql` |
| Muhammed Ahmet Sadi Kerimi (in the repo) | `reviews.py`, `notifications.py` | `q05_profile_ratings_by_role.sql` | `20261201190000_create_review_and_notification.sql` |

## Team
| Member | Student ID | Responsibilities | Tables |
|---|---|---|---|
| Cemşah Aksünger (Team Leader) | 150230067 | Loans, returns, consistency | loan, loan_event |
| Eren Ünel | 150230083 | Accounts, authentication | account, contact_preference |
| Mert Alma | 150230041 | Catalog, categories, prices | category, item |
| İsmail Köylü | 150230306 | Availability, requests, bulk rental requests | availability_period, borrow_request, request_group, request_group_member |
| Muhammed Ahmet Sadi Kerimi | 150230319 | Reviews, notifications | review, notification |

## Feature Ownership and Endpoints

The responsibilities and query IDs follow Milestones 1 and 2. The endpoint paths under
**Planned** are proposed for team integration. [Loan pages and actions](#loan-pages-and-actions)
lists the current Flask routes.

### Eren Ünel — Accounts and Authentication — Implemented

Owns `account` and `contact_preference`, FR-01 and FR-02, authentication and role checks
(NFR-01), and project setup and maintainability (NFR-06).

Apply `20261129200000_create_account_and_contact_preference.sql` first: every other table
references `account`. A deferred constraint trigger checks at commit that every account has a
contact preference, so registration inserts both rows in one transaction.
`20261209100000_add_email_verification.sql` (after the other migrations) adds e-mail
verification and allows re-registration; see "Registration and e-mail verification" below.
`20261221120000_add_phone_contact_preference.sql` (after the request group migration) adds the
phone number as a third contact method; see "Phone number as contact method" below.

| Method and route | Operation |
|---|---|
| `GET /` | Redirect to the profile when signed in, otherwise to the sign-in page |
| `GET /auth/register`, `POST /auth/register` | Register with student number, `@itu.edu.tr` e-mail, name, password and contact method (and phone number if it is shared); e-mails a 6-digit code |
| `GET /auth/verify`, `POST /auth/verify`, `POST /auth/verify/resend` | Enter the code to create the account and sign in; send a new code |
| `GET /auth/login`, `POST /auth/login`, `POST /auth/logout` | Sign in with e-mail and password (closed accounts are refused) and sign out |
| `GET /account`, `POST /account/edit` | View the profile; change the name, contact method and shared phone number |
| `POST /account/close` | Close the account after password confirmation (rules below) |
| `GET /account/history` | Lending and borrowing history in one list (Q-01) |
| `GET /admin/accounts?status=all\|active\|inactive` | Administrators list accounts |
| `POST /admin/accounts/<account_id>/status`, `POST /admin/accounts/<account_id>/delete` | Activate or deactivate an account; delete an account without history |

Closing or deactivating is refused while the account has an `awaiting_pickup`, `active` or
`return_reported` loan in either role. Otherwise, in one transaction, its pending requests are
withdrawn, pending requests for its items are rejected (the borrowers are notified), its items
are unlisted and `is_active` becomes `FALSE`. An account can be deleted only if it never
submitted a request and none of its items was ever requested; its unused items (and their
availability windows, via `ON DELETE CASCADE`) are deleted with it.

Registration and e-mail verification (TA feedback on FR-01):

- `POST /auth/register` stores the form in `pending_registration` (password and code only as
  salted hashes) and e-mails the code. The `account` row, with a new `account_id`, is created
  only when the code is confirmed, so unconfirmed sign-ups never appear in the rest of the app.
- A code is valid for 15 minutes and allows 5 wrong attempts. A new code can be sent after
  60 seconds, at most 5 codes per e-mail address in 24 hours. Registering again with the same
  address replaces the waiting registration (new `pending_id`, the daily count is kept).
- E-mail and student number are unique only among active accounts (partial unique indexes).
  After closing an account, its owner can register again and gets a new `account_id`; the
  old account keeps its history and cannot be reactivated while the new one is active.
- Signing in with the password of a registration that is still waiting opens the code page.
- Codes are sent over SMTP (`SMTP_*` and `MAIL_FROM` in `.env.example`). Without `SMTP_HOST`
  they are printed in the terminal that runs Flask, for development and demos.

For other features:

- `g.current_account` (and `current_account` in every template) is the signed-in active
  account with `account_id`, `full_name`, `role`, `email`, `contact_method` and `phone_number`, or `None`. It
  is loaded before every request; a session whose account was closed or deleted is cleared,
  so the other blueprints treat it as signed out.
- The loan page shows the other participant. While the loan is open, their e-mail is shown
  only if their contact method is `campus_email` and their phone number only if it is `phone`;
  otherwise they meet at the pickup location.

Phone number as contact method:

- `contact_method` is `at_pickup`, `campus_email` or `phone`. `contact_preference.phone_number`
  (and the same column of `pending_registration`) holds the number in E.164 form, e.g.
  `+905321234567`. A CHECK constraint requires a number exactly when the method is `phone`, so
  choosing another method removes the number; another CHECK enforces the format.
- The forms accept `0532 123 45 67`, `532 123 45 67`, `+90 532 123 45 67` or `0090…` (spaces,
  dashes, dots and brackets are ignored) and store the E.164 form.
- The number is personal data: it is shown only to the other participant of an open loan (web
  loan page and the mobile loan screen), and closing or deactivating the account removes it
  (the method becomes `at_pickup`).
- `seeds/accounts.py` gives every 4th sample account a fictional `+90500…` number without extra
  random draws, so the other generated values stay the same; in `seeds/demo_data.py` Deniz
  shares a phone number. Tests: `tests/test_phone_contact.py`.
- Passwords are stored with `werkzeug.security.generate_password_hash` (salted scrypt).
- Registration always creates students. Make the first administrator in SQL:
  `UPDATE public.account SET role = 'admin' WHERE email = '…@itu.edu.tr' AND is_active;`
- İsmail: the acceptance transaction should re-check `is_active` for both accounts after
  locking the item, because closing an account takes the same item locks.

### Mert Alma — Catalog and Categories — Implemented

Owns `category` and `item`, FR-03 and FR-04, paid rentals (the price columns of
`item` and `borrow_request`), and server-side input validation and protection (NFR-02).

| Method and route | Operation |
|---|---|
| `GET /categories` | Active categories with the number of listings students can see in each (0 included). |
| `GET /items?q=…&category=…&condition=…&price=…&max_price=…&sort=…&page=…` | Browse listed items. All parameters are optional: keyword, category, condition (`new`, `good`, `fair`, `worn`), price (`free`, `paid`), maximum price per hour, and sort (`newest`, `oldest`, `title`, `condition`, `popular` = most requested). The page shows how many listings match and a *Clear filters* link. Invalid values return 400. |
| `GET /items/<item_id>` | A listing with its owner (linked to the owner's ratings) and its hourly and daily price with example totals. Its owner also sees the earned, booked and pending totals of that listing. |
| `GET /items/mine`, `GET /items/new`, `GET /items/<item_id>/edit` | View your listings (each shows how many requests wait for your decision) and open the create or edit form. |
| `POST /items`, `POST /items/<item_id>/edit`, `POST /items/<item_id>/unlist`, `POST /items/<item_id>/delete` | Create, edit, unlist, or remove an owned listing. A listing with an open loan (awaiting pickup, out, or return not yet confirmed) cannot be removed (`409`), like an account with open loans cannot be closed. Removing a listing with request history unlists it and rejects all its pending requests, also those whose period has ended (each borrower gets a *listing removed* notification, which says that the request was rejected because the listing was removed). A request group is decided as a whole, so its pending partners on the owner's other listings are rejected too, with one notification per group. Unlisting keeps pending requests, because the owner can list the item again; the confirmation says how many are still waiting (requests whose period has ended are not counted, since they can no longer be accepted). After a removal the confirmation says how many pending requests were rejected. The form takes an optional price per hour and per day. |
| `GET /items/earnings?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD` | The owner's earnings from paid requests: earned (loans picked up, since payment is settled at pickup), booked (loans awaiting pickup whose period has not ended) and pending (requests the owner can still decide), as totals, per listing and per month in which the rental starts. One raw SQL aggregate with `SUM … FILTER` and `GROUPING SETS ((listing), (month), ())`; rejected and withdrawn requests, cancelled loans, free requests and requests or loans whose period passed before they were accepted or picked up are not counted. Both dates are optional and keep only rentals that start in that range; an invalid date is shown next to the date fields (`400`). |
| `POST /items/<item_id>/list` | The owner can publish an unlisted item again if its category is active and an administrator hasn't removed it. |
| `GET /admin/categories`, `POST /admin/categories`, `POST /admin/categories/<category_id>/edit`, `POST /admin/categories/<category_id>/delete` | Manage categories. Category deletion requires that no items reference it. |
| `POST /admin/items/<item_id>/unlist` | Unlist an item as an administrator and prevent its owner from publishing it again. Its pending requests are rejected and the borrowers notified. |
| `GET /admin/category-demand?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD` | Show visible item counts, requests, accepted requests and the acceptance rate by category (Q-02). Open the route without dates to display the report form. The date filter uses the index on `borrow_request.created_at` (`docs/q02_index.md`). Invalid dates are shown next to the date fields (`400`). |

**Paid rentals.** `20261211100000_add_hourly_price.sql` adds `item.hourly_price`,
`item.daily_price` (optional, at most 24 hours) and `borrow_request.total_price`. A listing
without a price is free. The total is *full days × daily price + remaining hours × hourly price*,
where the remaining hours never cost more than one day; without a daily price a day costs
24 hours. The function `public.rental_price()` holds this rule, and a trigger sets
`total_price` when a request is inserted, ignoring any value the application sends, so a later
price change does not affect existing requests and the stored price cannot be updated. Q-03
returns the price of each free slot. The search page sends that price with the request, and a
request is refused (nothing is saved) when the stored total differs because the owner changed the
price in the meantime. The request list and loan page show the stored total.
Payment itself is out of scope: it is settled at pickup.

**Input security (NFR-02).** Every blueprint validates the session-bound CSRF token on POST
(`csrf.py`) and every form includes it. All SQL uses psycopg parameters; values that select SQL
text, such as the browse sort order, are looked up in fixed mappings. Jinja autoescaping is on
and no template marks text as safe. Forms are validated on the server and invalid submissions
change nothing. `app.py` sends `Content-Security-Policy` (this origin only, no framing),
`X-Content-Type-Options`, `X-Frame-Options` and `Referrer-Policy` on every response, marks the
session cookie `HttpOnly`, and refuses request bodies over 256 KiB with 413 (the largest valid
listing form fits).

To populate a demo database, apply the account and catalog migrations, create or seed at
least two active student accounts, and set `DATABASE_URL` to the demo database. Run
`python -m seeds.catalog` for 12 categories and 1,000 items (two in five with a price). Use
`--items` for a smaller sample or `--seed` for different repeatable data. The script requires
empty catalog tables. After applying the remaining migrations, run
`python -m seeds.availability_and_requests`. It attaches windows and requests to the sample items.
Finally run `python -m seeds.reviews` for about 6,000 reviews of the completed loans.

For the demonstration, use `python -m seeds.demo_data` instead. Apply all migrations to an empty
database and set `DATABASE_URL` and `DEMO_PASSWORD` first. It adds five accounts (one
administrator), 9 categories and 16 items with an inactive and an empty category, paid and free
listings, hourly and whole-day requests, competing requests, an overdue loan and reviews. The
script's docstring lists the scenarios.

Tests: `tests/test_catalog.py` (set `DATABASE_URL`; every test rolls back its changes) covers
categories, browse filters and sorting, prices and the price trigger, and the NFR-02
checks (invalid filters, SQL text in parameters, escaped script tags, missing CSRF tokens,
security headers and the request size limit).

### İsmail Köylü — Availability and Requests — Implemented

Owns `availability_period` and `borrow_request`, FR-05 and FR-06, and search performance (NFR-04).

Apply `20261129202000_create_availability_period_and_borrow_request.sql` after the account and
category/item migrations and before the loan migration; Mert's category/item migration needs a
timestamp between `20261129200000` and `20261129202000`. If `account`, `category` or `item` is
missing, the migration stops with a message that names the missing tables. It enables
`btree_gist` for the exclusion constraint that keeps the windows of one item from overlapping.
A trigger rejects requests for one's own item, keeps the item, borrower and time period of a
request fixed, and allows status changes only from `pending`.

`20261210120000_hourly_availability_and_requests.sql` (Cemşah Aksünger) replaced the inclusive
`DATE` columns of both tables with half-open `[start_at, end_at)` `TIMESTAMPTZ` ranges with
minute precision. Existing rows keep their days: `start_at` is the first day at 00:00 and
`end_at` the day after the last day at 00:00, Europe/Istanbul time. Two ranges `[a, b)` and
`[c, d)` overlap when `a < d AND b > c`. Touching windows such as 09:00–12:00 and 12:00–15:00
do not overlap and are stored as separate rows, but sending, accepting and searching treat them
as one continuous period: `range_agg` joins them, and a request must lie inside the union of
the item's windows. This needs PostgreSQL 14 or newer (multiranges).

| Method and route | Operation |
|---|---|
| `GET /availability?page=…` | The signed-in owner's items (25 per page) with the next window, upcoming windows and pending requests; links to each item's availability page, also before anybody has requested the item |
| `GET /items/<item_id>/availability` | The owner's windows and the accepted bookings that the windows must keep covered |
| `POST /items/<item_id>/availability` | Add a window (not in the past, no overlap; a touching window stays a separate row) |
| `POST /items/<item_id>/availability/bulk` | Add one window per day for up to 60 days with the same daily hours; if one overlaps an existing window, none are added |
| `POST /items/<item_id>/availability/<period_id>/edit`, `POST /items/<item_id>/availability/<period_id>/delete` | Change or remove a window; refused (`409`) if an open loan would no longer be covered by the windows |
| `GET /items/available?start_date=…&start_time=…&end_date=…&end_time=…&category_id=…&item_id=…&q=…&page=…` | Matching windows for the time range (Q-03), 50 per page with the total number of matches. Each row shows the free slot inside the range, marks a full match and has a Request button for that slot. Full-match rows also have a **Together** checkbox for bulk rental. Mert's listing page links here with `item_id` to search one item. |
| `POST /requests` | Send a request for a time period the item's windows cover (not for one's own item, no overlapping pending request of one's own, not for a period of an open loan or while the item is overdue) |
| `GET /requests?direction=incoming\|outgoing&page=…` | Requests for my items or sent by me, pending first, 25 per page |
| `POST /requests/<request_id>/withdraw` | Borrower withdraws a pending request |
| `POST /requests/<request_id>/accept` | Owner accepts; opens the loan and redirects to its timeline |
| `POST /requests/<request_id>/reject` | Owner rejects; the borrower is notified |
| `POST /requests/groups` | Bulk rental: send 2–10 full-match listings of one owner for the searched period as one request group; every listing passes the checks of `POST /requests`, or nothing is saved |
| `POST /requests/groups/<group_id>/withdraw` | Borrower withdraws all requests of a pending group |
| `POST /requests/groups/<group_id>/accept` | Owner accepts the whole group: one loan per listing, all or nothing; competing requests are rejected, a competing group as a whole |
| `POST /requests/groups/<group_id>/reject` | Owner rejects the whole group; the borrower gets one notification |

The single-request routes answer `409` for a member of a group, and another account's group
answers `404`, like another account's request.

The main menu shows **Find items**, **Requests** and **My availability** to signed-in users.

Q-03 lists each matching window of a listed item whose owner and category are active and which
is not the viewer's own. A window matches when it overlaps the searched range and no open loan
overlaps its part inside the range; an item with an overdue loan is left out. Matching windows
of one item that touch are listed as one continuous window, and windows separated by a gap are
listed separately.

Every change to windows or decisions locks the item row first, like the loan transitions.
Sending a request locks the borrower's account row (`FOR SHARE`) and then the item row
(`FOR UPDATE`), the same order as closing an account. So a request is either committed before
the account starts closing (and is withdrawn by it) or sees the closed account, and two
requests for the same item are checked one after the other (no duplicate pending request, no
request for a period booked in the meantime). Accepting runs in one transaction: lock the item,
lock the request and re-check that it is pending, its period has not ended, the item is listed,
both accounts and the category are active and the windows cover the period; then mark it
accepted, call `open_accepted_loan` (rejects overlapping open loans and overdue items), notify
the borrower, and reject and notify the other pending requests that overlap the accepted
period. Any error rolls back all of it.

Bulk rental (`20261221090000_add_request_groups.sql`, design in
[docs/bulk_rental.md](docs/bulk_rental.md)): `request_group (group_id)` and
`request_group_member (request_id, group_id)` tie 2–10 ordinary `borrow_request` rows together;
`borrow_request` itself does not change. A deferred constraint trigger checks at commit that a
group has 2–10 members with one borrower, one owner, one time period and creation time, one
status and decision time, and different listings; membership rows cannot change. A decision
locks the listings in `item_id` order and then, in **one** `request_id`-ordered statement, the
decided requests, the competing pending requests and all members of their groups (the lock set
of Section 4.1 of the design), so two acceptances whose competing requests are in one group
cannot deadlock. Single acceptances use the same lock set. Every path that decides requests
(decisions, competing rejections, account closing) sends one notification per group through
`notify_request_decisions` in `services/notifications.py`. Each listing of an accepted group
gets its own loan, so loans and reviews work per listing as before.

Sample data: `python -m seeds.availability_and_requests` fills both tables on a database that
already has accounts, categories and items (about 2,400 windows and 10,000 requests). Accepted
requests get their loan, loan events and notifications with statuses that match the time
period, so the data passes the checks the script runs at the end. Performance (NFR-04):
`python -m benchmarks.nfr04_search`, results in [docs/nfr04_search_performance.md](docs/nfr04_search_performance.md).
Tests: `tests/test_hourly_availability_and_loans.py`, `tests/test_availability_coverage.py` and
`tests/test_request_groups.py` (bulk rental; set `DATABASE_URL`; every test rolls back its
changes).

### Cemşah Aksünger — Loans and Returns — Implemented

Owns `loan` and `loan_event`, FR-07 and FR-08, transaction consistency (NFR-03), and the
overdue-loan queue (Q-04). [Loan pages and actions](#loan-pages-and-actions) covers pickup, cancellation, returns,
and the timeline. Integration with the request acceptance route is planned with İsmail.

### Muhammed Ahmet Sadi Kerimi — Reviews and Notifications — Implemented

Owns `review` and `notification`, FR-09 and FR-10, usability (NFR-05), and database setup,
backup, and restore (NFR-07).

Apply `20261201190000_create_review_and_notification.sql` after the loan migration (it also
uses `account`, `item` and `borrow_request`). A trigger allows a review only from a participant
of a completed loan, and `UNIQUE (loan_id, author_id)` limits each loan to two reviews.

| Method and route | Operation |
|---|---|
| `GET /loans/<loan_id>/reviews` | Both reviews of a completed loan and the form for the signed-in participant's own review |
| `POST /loans/<loan_id>/reviews` | Participant reviews the other party once (rating 1–5, optional comment) |
| `POST /reviews/<review_id>/edit`, `POST /reviews/<review_id>/delete` | Author edits or deletes their own review |
| `GET /accounts/<account_id>/ratings` | Profile averages as lender and as borrower (Q-05) and the latest received reviews |
| `POST /admin/reviews/<review_id>/delete` | Administrator removes an inappropriate review |
| `GET /notifications?page=…` | Recipient's notifications, newest first, 20 per page |
| `POST /notifications/<notification_id>/read`, `POST /notifications/<notification_id>/open` | Mark as read and stay on the list, or mark as read and open the related loan |
| `POST /notifications/read-all`, `POST /notifications/<notification_id>/delete` | Mark all as read or remove a notification |

Invalid review input returns `400` with the message beside the field and keeps the entered
values. Notifications of other users return `404`. The navigation bar shows the unread count
through the `unread_notification_count()` template global.

To notify a request decision (İsmail), call
`NotificationRepository(connection).create(recipient_id, request_id, "accepted" | "rejected")`
on the acceptance or rejection transaction's connection, so the notification commits together
with the decision. Loan transitions keep using `repositories/loan_notifications.py`.

Sample data: after `python -m seeds.availability_and_requests`, run `python -m seeds.reviews`
(`--reviews 6000`, `--seed 302`). On the benchmark data (about 3,500 completed loans) it writes
6,000 reviews: each owner and borrower reviews a loan at most once, ratings lean positive but
every account keeps a fixed standing, so Q-05 averages range from about 2.5 to 4.9, and every
review is dated after its loan was completed. The script refuses to run when `review` has rows
and commits only if its checks pass.

Configuration and backups (NFR-07): copy [`.env.example`](.env.example) to `.env` for the
required settings, and follow [docs/backup_restore.md](docs/backup_restore.md) to back up,
restore and verify the database.

## Project status
- [x] Milestone 1 – Project proposal
- [x] Milestone 2 – ER diagram and data model design
- [x] Milestone 3 – Database implementation and Flask app
- [ ] Milestone 4 – Final demo and documentation

## Milestone 4 Plan — Planned

Deadline: 22 December 2026, 23:59 (only the team leader submits). The remaining work comes from
the Milestone 3 report (Section 9.1) and the Milestone 4 deliverables. Every member keeps their
tables from Milestones 1–3, writes the normalization and documentation parts for those tables,
and works on a feature branch with a pull request as before.

The first dates (design agreed on 16 December, code freeze on 19 December) have passed: the
bulk rental design was still in review and no implementation pull request was open. Updated
dates (proposal):

| Date | Milestone |
|---|---|
| 21 Dec, 18:00 | Code freeze: every feature pull request merged into `main`; afterwards only fixes |
| 21 Dec | Seeds, demonstration data, NFR checks and screenshots on the final `main` |
| 22 Dec | Report (Milestone 4 template) and presentation slides complete; Cemşah submits both by 23:59. No commits after 23:59 |
| 23 Dec, 10:35 | Presentation (Group 14, room Z-19); the live demo follows on the date the TA sets |

Bulk rental (TA feedback): a borrower requests several listings of the same owner
for one time period in a single request. The proposal for the design document is that each
listing keeps its own `borrow_request` and `loan` row, so the existing rules and tests stay
valid; a new group row ties them together; the owner accepts or rejects the group as a whole
in one transaction; and after the group is completed each participant writes one review.
**Decision (proposed by İsmail on 19 December): bulk rental is not built in Milestone 4.** The
time before the code freeze is too short to build and test the request, loan and review sides
together. The design and a tested prototype are in pull request #16 (`docs/bulk_rental.md`),
and the final report describes bulk rental as the designed next step. The team confirms the
decision by approving pull requests #15 and #16.

**Update (21 December): the request side of bulk rental is built** (İsmail, pull request
"Add bulk rental requests"), following Section 4 of the design: sending, withdrawing, accepting
and rejecting a group, the lock set, and one notification per group. Each listing of an
accepted group keeps its own loan and its own reviews, so the loan side and the reviews work
unchanged; the group loan actions (Section 6) and one review per group (Section 7) stay the
next step.

| Member | Features and fixes | Normalization (3NF/BCNF) | Documentation sections |
|---|---|---|---|
| Cemşah Aksünger (Team Leader) | End-to-end review of the full flow; review of the bulk rental design (loan side, Section 6 of the design) | `loan`, `loan_event` | Loan lifecycle, transactions and consistency (NFR-03), Q-04; demo script; assembling and submitting the final document |
| Eren Ünel | Automated tests for the account flows; Supabase: apply the newest migrations, SMTP for verification e-mails | `account`, `contact_preference`, `pending_registration` | Final ER diagram and ER-to-table mapping; authentication and authorization; setup and run instructions; Q-01 |
| Mert Alma | Owner earnings summary for paid rentals (raw SQL aggregate); catalog edge cases; README description updated for paid rentals | `category`, `item` | CRUD operations and their implementation; Q-02; input safety (NFR-02) |
| İsmail Köylü | Bulk rental design document and prototype (pull request #16); bulk rental request side (groups on the search and request pages); NFR-04 measured again | `availability_period`, `borrow_request`, `request_group`, `request_group_member` (built for bulk rental) | Flask architecture and the full route list with each route's database work; FR-05, FR-06, Q-03, NFR-04 |
| Muhammed Ahmet Sadi Kerimi | Review of the bulk rental design (reviews and notifications, Section 7 of the design); review seed for the benchmark data (about 6,000 reviews); 360 px check (NFR-05); restore test on the final data (NFR-07) | `review`, `notification` | Project overview; complex queries section (each owner explains their own query); Q-05; NFR-05, NFR-07 |

Optional, only if time remains before the code freeze: a separate JSON API for a mobile client.

## Local Development

1. Use Python 3.10 or newer and install dependencies with `python -m pip install -r requirements.txt`.
2. Set `DATABASE_URL` to your PostgreSQL connection string and `SECRET_KEY` to a random secret in your shell.
3. Start Flask with `python -m flask --app app run`.

## Loan Pages and Actions

Apply the loan migration after `account` and `borrow_request`. The routes also use `item`,
and loan updates write to `notification`.

The loan blueprint uses the signed Flask session's `account_id`. The account blueprint
and sign-in route are planned. After that integration, visit `/loans/overdue` for the queue
or `/loans/<loan_id>` for the timeline. The timeline displays the actions available to the
signed-in participant. A successful action returns a `303` to that timeline. Authorization,
invalid form submissions, and loan conflicts render HTML error pages with their HTTP status.

| Method and route | Operation |
|---|---|
| `GET /loans/<loan_id>` | Loan details and timeline for its participants |
| `GET /loans/overdue` | Q-04 overdue queue for participants and administrators |
| `POST /loans/<loan_id>/pickup` | Owner confirms pickup |
| `POST /loans/<loan_id>/cancel` | Either participant cancels before pickup |
| `POST /loans/<loan_id>/report-return` | Borrower reports the return |
| `POST /loans/<loan_id>/confirm-return` | Owner confirms the return |

For request acceptance, acquire the `item` row lock first with
`LoanRepository(connection).lock_item_for_request(request_id, owner_id)`. Validate the
request and availability and then mark it accepted. In that same transaction, call
`open_accepted_loan(LoanRepository(connection), request_id, owner_id, decided_at)`
to create the loan and its first event. The helper checks for overlapping open loans
and overdue loans while the item remains locked. The acceptance handler writes the
notification and handles the competing requests before committing. Let any loan error
propagate out of the transaction to roll back the request decision as well.

The app factory accepts an `account_id_reader`, an `open_transaction` context manager,
and a `notification_writer`. A configured notification writer runs on the supplied database
connection within the caller's transaction so the loan update, timeline entry, and notification
commit together.
