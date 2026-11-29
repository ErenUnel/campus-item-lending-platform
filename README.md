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
├── db.py                       # Open PostgreSQL connections and manage transactions
├── routes/                     # Handle HTTP requests, sessions, and responses
│   └── loans.py
├── services/                   # Apply business rules and coordinate database operations
│   └── loans.py
├── repositories/               # Execute parameterized raw SQL
│   ├── loans.py
│   └── loan_notifications.py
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

### File Naming

Use `snake_case` for Python module names. Keep the same feature name in `routes/`,
`services/`, and `repositories/` where that feature needs a file. Place standalone
queries in `sql/queries/` with the Milestone 2 query ID as a prefix. Name Supabase
migrations with a `YYYYMMDDHHMMSS_` prefix and use the Milestone 2 table names.
Choose migration timestamps so referenced tables are created before their foreign keys.

| Owner | Python module names | Query file | Migration file |
|---|---|---|---|
| Eren Ünel (planned) | `accounts.py` | `q01_account_loan_history.sql` | `YYYYMMDDHHMMSS_create_account_and_contact_preference.sql` |
| Mert Alma (planned) | `catalog.py` | `q02_category_demand.sql` | `YYYYMMDDHHMMSS_create_category_and_item.sql` |
| İsmail Köylü (planned) | `availability.py`, `borrow_requests.py` | `q03_available_items.sql` | `YYYYMMDDHHMMSS_create_availability_period_and_borrow_request.sql` |
| Cemşah Aksünger (in the repo) | `loans.py`, `repositories/loan_notifications.py` | `q04_overdue_loans.sql` | `20261129205600_create_loan_and_loan_event.sql` |
| Muhammed Ahmet Sadi Kerimi (planned) | `reviews.py`, `notifications.py` | `q05_profile_ratings_by_role.sql` | `YYYYMMDDHHMMSS_create_review_and_notification.sql` |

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
**Planned** are proposed for team integration. The [Loan API](#loan-api) lists the current Flask routes.

### Eren Ünel — Accounts and Authentication — Planned

Owns `account` and `contact_preference`, FR-01 and FR-02, authentication and role checks
(NFR-01), and project setup and maintainability (NFR-06).

| Proposed endpoints | Work |
|---|---|
| `POST /auth/register`, `POST /auth/login`, `POST /auth/logout` | Register an account and its contact preference, verify the password hash, and manage the Flask session. |
| `GET /account`, `PATCH /account`, `POST /account/close` | View or update the current profile and contact method. Close the account when it has no open loans and preserve its history. |
| `GET /account/history` | Show lending and borrowing history in one result (Q-01). |
| `GET /admin/accounts`, `PATCH /admin/accounts/<account_id>`, `DELETE /admin/accounts/<account_id>` | List and activate or deactivate accounts. Delete an account only when its request and loan history is empty. |

### Mert Alma — Catalog and Categories — Planned

Owns `category` and `item`, FR-03 and FR-04, and server-side input validation and protection (NFR-02).

| Proposed endpoints | Work |
|---|---|
| `GET /categories`, `GET /items`, `GET /items/<item_id>` | Browse active categories and listed items. Filter by category and keyword. |
| `POST /items`, `PATCH /items/<item_id>`, `DELETE /items/<item_id>` | Create, edit, or unlist owned items. Delete items only when they have no request history. |
| `POST /admin/categories`, `PATCH /admin/categories/<category_id>`, `DELETE /admin/categories/<category_id>` | Create, rename, deactivate, or delete categories. Category deletion requires that no items reference it. |
| `PATCH /admin/items/<item_id>` | Unlist an item as an administrator. |
| `GET /admin/category-demand` | Show item counts and borrowing demand by category (Q-02). |

### İsmail Köylü — Availability and Requests — Planned

Owns `availability_period` and `borrow_request`, FR-05 and FR-06, and search performance (NFR-04).

| Proposed endpoints | Work |
|---|---|
| `GET /items/<item_id>/availability`, `POST /items/<item_id>/availability`, `PATCH /items/<item_id>/availability/<period_id>`, `DELETE /items/<item_id>/availability/<period_id>` | View and maintain availability periods. Keep open loans covered when changing a period. |
| `GET /items?start_date=…&end_date=…` | Add date filtering to the catalog endpoint with Mert and exclude conflicting or overdue loans (Q-03). |
| `POST /requests`, `GET /requests?direction=…` | Submit requests and view incoming or outgoing requests. |
| `POST /requests/<request_id>/withdraw`, `POST /requests/<request_id>/accept`, `POST /requests/<request_id>/reject` | Withdraw a pending request or record the owner's decision. Call the loan service from the acceptance transaction. |

### Cemşah Aksünger — Loans and Returns — Implemented Loan API

Owns `loan` and `loan_event`, FR-07 and FR-08, transaction consistency (NFR-03), and the
overdue-loan queue (Q-04). The [Loan API](#loan-api) covers pickup, cancellation, returns,
and the timeline. Integration with the request acceptance route is planned with İsmail.

### Muhammed Ahmet Sadi Kerimi — Reviews and Notifications — Planned

Owns `review` and `notification`, FR-09 and FR-10, usability (NFR-05), and database setup,
backup, and restore (NFR-07).

| Proposed endpoints | Work |
|---|---|
| `POST /loans/<loan_id>/reviews`, `PATCH /reviews/<review_id>`, `DELETE /reviews/<review_id>` | Let each participant review the other once after a completed loan and edit or delete their own review. |
| `GET /accounts/<account_id>/ratings`, `DELETE /admin/reviews/<review_id>` | Show profile averages by lending or borrowing role (Q-05) and let admins remove inappropriate reviews. |
| `GET /notifications`, `GET /notifications/unread-count`, `PATCH /notifications/<notification_id>/read`, `DELETE /notifications/<notification_id>` | Show and manage the recipient's notifications and unread count. |

## Project status
- [x] Milestone 1 – Project proposal
- [x] Milestone 2 – ER diagram and data model design
- [ ] Milestone 3 – Database implementation and Flask app
- [ ] Milestone 4 – Final demo and documentation

## Local Development

1. Use Python 3.10 or newer and install dependencies with `python -m pip install -r requirements.txt`.
2. Set `DATABASE_URL` to your PostgreSQL connection string and `SECRET_KEY` to a random secret in your shell.
3. Start Flask with `python -m flask --app app run`.

## Loan API

Apply the loan migration after `account` and `borrow_request`. The routes also use `item`,
and loan updates write to `notification`.

The Milestone 3 endpoints return JSON. The API uses the signed Flask session's
`account_id`, supplied by the team's sign-in flow. After signing in, call
`GET /loans/csrf-token` with the same session and send its token in the `X-CSRF-Token`
header for requests that change a loan.

| Method and route | Operation |
|---|---|
| `GET /loans/csrf-token` | Get the current session's token for loan updates |
| `GET /loans/<loan_id>` | Loan details and timeline for its participants |
| `GET /loans/overdue` | Q-04 overdue loans for the current account |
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
