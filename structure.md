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
| Eren Ünel (planned) | `accounts.py` | `q01_account_loan_history.sql` | `YYYYMMDDHHMMSS_create_account_and_contact_preference.sql` |
| Mert Alma (in the repo) | `catalog.py` | `q02_category_demand.sql` | `20261129201000_create_category_and_item.sql` |
| İsmail Köylü (planned) | `availability.py`, `borrow_requests.py` | `q03_available_items.sql` | `YYYYMMDDHHMMSS_create_availability_period_and_borrow_request.sql` |
| Cemşah Aksünger (in the repo) | `loans.py`, `repositories/loan_notifications.py` | `q04_overdue_loans.sql` | `20261129205600_create_loan_and_loan_event.sql` |
| Muhammed Ahmet Sadi Kerimi (in the repo) | `reviews.py`, `notifications.py` | `q05_profile_ratings_by_role.sql` | `20261201190000_create_review_and_notification.sql` |

## Team
| Member | Student ID | Responsibilities | Tables |
|---|---|---|---|
| Cemşah Aksünger (Team Leader) | 150230067 | Loans, returns, consistency | loan, loan_event |
| Eren Ünel | 150230083 | Accounts, authentication | account, contact_preference |
| Mert Alma | 150230041 | Catalog, categories | category, item |
| İsmail Köylü | 150230306 | Availability, requests | availability_period, borrow_request |
| Muhammed Ahmet Sadi Kerimi | 150230319 | Reviews, notifications | review, notification |

## Feature Ownership and Endpoints

The responsibilities and query IDs follow Milestones 1 and 2. The endpoint paths under
**Planned** are proposed for team integration. [Loan pages and actions](#loan-pages-and-actions)
lists the current Flask routes.

### Eren Ünel — Accounts and Authentication — Planned

Owns `account` and `contact_preference`, FR-01 and FR-02, authentication and role checks
(NFR-01), and project setup and maintainability (NFR-06).

| Proposed endpoints | Work |
|---|---|
| `GET /auth/register`, `POST /auth/register`, `GET /auth/login`, `POST /auth/login`, `POST /auth/logout` | Render the sign-in and registration forms, register an account and its contact preference, verify the password hash, and manage the Flask session. |
| `GET /account`, `POST /account/edit`, `POST /account/close` | View or update the current profile and contact method. Close the account when it has no open loans and preserve its history. |
| `GET /account/history` | Show lending and borrowing history in one result (Q-01). |
| `GET /admin/accounts`, `POST /admin/accounts/<account_id>/status`, `POST /admin/accounts/<account_id>/delete` | List and activate or deactivate accounts. Delete an account only when its request and loan history is empty. |

### Mert Alma — Catalog and Categories — Implemented

Owns `category` and `item`, FR-03 and FR-04, and server-side input validation and protection (NFR-02).

| Method and route | Operation |
|---|---|
| `GET /categories`, `GET /items?category=<category_id>&q=<keyword>&page=<page>`, `GET /items/<item_id>` | Browse active categories, filter listed items by category or keyword, and open a listing. All search parameters are optional. |
| `GET /items/mine`, `GET /items/new`, `GET /items/<item_id>/edit` | View your listings and open the create or edit form. |
| `POST /items`, `POST /items/<item_id>/edit`, `POST /items/<item_id>/unlist`, `POST /items/<item_id>/delete` | Create, edit, unlist, or remove an owned listing. Removing a listing with request history unlists it. |
| `GET /admin/categories`, `POST /admin/categories`, `POST /admin/categories/<category_id>/edit`, `POST /admin/categories/<category_id>/delete` | Manage categories. Category deletion requires that no items reference it. |
| `POST /admin/items/<item_id>/unlist` | Unlist an item as an administrator. |
| `GET /admin/category-demand?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD` | Show item counts and borrowing demand by category (Q-02). Open the route without dates to display the report form. |

To populate a demo database, apply the account and catalog migrations, create or seed at
least two active student accounts, and set `DATABASE_URL` to the demo database. Run
`python -m seeds.catalog` for 12 categories and 1,000 items. Use `--items` for a smaller
sample or `--seed` for different repeatable data. The script requires empty catalog tables.
After applying the remaining migrations, run `python -m seeds.availability_and_requests`
once the availability feature is integrated. It attaches windows and requests to the sample items.

### İsmail Köylü — Availability and Requests — Planned

Owns `availability_period` and `borrow_request`, FR-05 and FR-06, and search performance (NFR-04).

| Proposed endpoints | Work |
|---|---|
| `GET /items/<item_id>/availability`, `POST /items/<item_id>/availability`, `POST /items/<item_id>/availability/<period_id>/edit`, `POST /items/<item_id>/availability/<period_id>/delete` | View and maintain availability periods. Keep open loans covered when changing a period. |
| `GET /items?start_date=…&end_date=…` | Add date filtering to the catalog endpoint with Mert and exclude conflicting or overdue loans (Q-03). |
| `POST /requests`, `GET /requests?direction=…` | Submit requests and view incoming or outgoing requests. |
| `POST /requests/<request_id>/withdraw`, `POST /requests/<request_id>/accept`, `POST /requests/<request_id>/reject` | Withdraw a pending request or record the owner's decision. Call the loan service from the acceptance transaction. |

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

Configuration and backups (NFR-07): copy [`.env.example`](.env.example) to `.env` for the
required settings, and follow [docs/backup_restore.md](docs/backup_restore.md) to back up,
restore and verify the database.

## Project status
- [x] Milestone 1 – Project proposal
- [x] Milestone 2 – ER diagram and data model design
- [ ] Milestone 3 – Database implementation and Flask app
- [ ] Milestone 4 – Final demo and documentation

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
