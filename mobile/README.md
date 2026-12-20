# Kampüs Paylaş

Expo / React Native client for students and administrators. The Turkish interface uses
the same service transactions, authorization checks and price calculations as Flask's Jinja pages.

| Tab | Workflows |
| --- | --- |
| Keşfet | Keyword, category, listing and time filters, full and partial matches, total price, request confirmation |
| Katalog | Categories, listing search, sorting, price and condition filters, details and price examples |
| Talepler | Incoming and outgoing requests, decisions, withdrawal, grouped requests decided or withdrawn together, pickup, cancellation, return and reviews |
| Bildirim | Unread badge, open related loan, mark read, mark all read and delete |
| Hesabım | Profile, contact preference, account closure, ratings, loan history and overdue queue |
| Hesabım (student) | Create, edit, publish, unlist or remove listings, manage single and repeated time windows |
| Hesabım (admin) | Account status and deletion, categories and demand report. Moderate listings from details and reviews from ratings. |

Registration and verification are available before login. Configure SMTP on Flask to deliver
codes. Without SMTP, the development server prints them to its console. Never expose this log.

## Local development

1. From the repository root, install the dependencies with `python -m pip install -r requirements.txt`.
   On Windows install `tzdata` too if the Istanbul time zone is unavailable.
   Set server-side `DATABASE_URL` and `SECRET_KEY` in the shell. Use a migrated PostgreSQL
   database. For demo accounts, use an empty database, apply `supabase/migrations/*.sql` in
   filename order, set a temporary `DEMO_PASSWORD`, then run `python -m seeds.demo_data`.
2. Run `python -m flask --app app run --port 5000`.
3. In a second terminal, from this mobile directory, run `npm ci` then `npm start`.
   Open in a compatible Expo Go client or start the Android emulator and press **a**.
   Android emulator uses `http://10.0.2.2:5000` and iOS Simulator uses
   `http://127.0.0.1:5000`. For the web preview, use `npm run web` instead. Metro
   forwards local browser requests to Flask on port 5000.
4. For a physical phone on a trusted development network, set
   `EXPO_PUBLIC_API_URL=http://<computer-LAN-IP>:5000` in `mobile/.env.local`,
   bind the Flask development server to that LAN address using `--host`, and restart Expo.
   Use only disposable demo credentials over HTTP. Use HTTPS and secure session cookies for
   deployments. Never put database credentials or Flask secrets in the Expo app.

## API contract

Routes are under `/api/v1`. Include the signed session cookie on all requests.
Read `csrf` from the session response and send it in `X-CSRF-Token` on every POST.
Replace the token whenever a session response returns a new one. No database schema changes are needed.

| Method | Path | Behavior |
| --- | --- | --- |
| GET | /session | Returns name or null and a CSRF token |
| POST | /login | Authenticate with email and password. Pending registrations resume verification |
| POST | /logout | Clears the session |
| GET | /availability | start_date, start_time, end_date, end_time, optional q and page |
| GET | /requests | direction=incoming or outgoing (default), optional page |
| POST | /requests | JSON item_id, the four returned slot fields and expected_price |
| POST | /requests/{id}/withdraw | Withdraw a pending request belonging to the caller |

Additional routes follow the same URL patterns as the Flask UI, under the API prefix.
POST bodies use JSON objects with string values matching the Flask form names.

| Area | GET | POST |
| --- | --- | --- |
| Registration | /verify | /register, /verify, /verify/resend |
| Profile | /account, /account/history | /account/edit, /account/close |
| Catalog | /categories, /items, /items/mine, /items/new, /items/{id}, /items/{id}/edit | /items, /items/{id}/{edit,list,unlist,delete} |
| Availability | /availability/mine, /items/{id}/availability | /items/{id}/availability with no suffix, /bulk, /{period_id}/edit or /{period_id}/delete |
| Requests | /requests | /requests/{id}/accept, /requests/{id}/reject, /requests/groups/{id}/{accept,reject,withdraw} |
| Loans | /loans/overdue, /loans/{id} | /loans/{id}/{pickup,cancel,report-return,confirm-return} |
| Reviews | /loans/{id}/reviews, /accounts/{id}/ratings | /loans/{id}/reviews, /reviews/{id}/{edit,delete} |
| Notifications | /notifications, /notifications/count | /notifications/read-all, /notifications/{id}/{open,read,delete} |
| Administration | /admin/accounts, /admin/categories, /admin/category-demand | /admin/accounts/{id}/{status,delete}, /admin/categories, /admin/categories/{id}/{edit,delete}, /admin/items/{id}/unlist, /admin/reviews/{id}/delete |

Use Istanbul dates (YYYY-MM-DD) and times (HH:MM). IDs and non-null prices are strings.
A null price means free, sent as `"free"` in expected_price. A partial result has
`full: false`. Confirm its returned interval before submitting.

Requests sent together from the web search page form a group. Request rows carry
`group_id` (null for a single request), `group_size`, `group_total`, `group_conflict`
and `group_start`, which marks the row that shows the group's actions. Single-request
actions answer 409 for a member. Group accept returns `loan_ids`, `members` and
`rejected`; group reject and withdraw return `members`. Notifications carry `group_size`.

## Checks

From this directory run `npm run typecheck`, `npm run lint` and
`npx expo export --platform android --platform ios --platform web`.
From the repository root with a migrated test database configured, run
`python -m unittest discover -s tests`. Mobile integration fixtures roll back.
