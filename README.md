# Campus Item Lending Platform

BBF 302E Database Systems – Term Project (Fall 2026) · Team **AstonVilla**

A Flask web application where university students lend, borrow and rent items (calculators, textbooks, lab equipment, sports gear). A listing is free to borrow, or its owner sets an hourly price and an optional daily price; the database stores the total price of each request when it is sent, and owners see their earnings per listing. Payment is settled between the students at pickup. Owners list items with hourly availability windows, borrowers send requests for a time period, and accepted requests become loans whose pickup and return are tracked. Users can review each other after a loan and receive in-app notifications; admins manage categories, accounts and overdue loans.

## Tech stack
- Python / Flask with Jinja templates
- PostgreSQL (raw, parameterized SQL — no ORM)
- psycopg driver

## Team
| Member | Student ID | Responsibilities | Tables |
|---|---|---|---|
| Cemşah Aksünger (Team Leader) | 150230067 | Loans, returns, consistency | loan, loan_event |
| Eren Ünel | 150230083 | Accounts, authentication | account, contact_preference |
| Mert Alma | 150230041 | Catalog, categories, paid rentals | category, item |
| İsmail Köylü | 150230306 | Availability, requests, bulk rental requests | availability_period, borrow_request, request_group, request_group_member |
| Muhammed Ahmet Sadi Kerimi | 150230319 | Reviews, notifications | review, notification |

## Project status
- [x] Milestone 1 – Project proposal
- [x] Milestone 2 – ER diagram and data model design
- [x] Milestone 3 – Database implementation and Flask app
- [ ] Milestone 4 – Final demo and documentation

Flask renders the loan timeline and overdue queue as Jinja pages. Loan actions use HTML
forms with a hidden CSRF token and redirect back to the timeline after submission.
See [local setup](structure.md#local-development), [the shared form conventions](structure.md#browser-routes-and-forms),
and [the implemented loan routes](structure.md#loan-pages-and-actions).

## Mobile client

The [Expo / React Native client](mobile/README.md) uses the Flask JSON API under
`/api/v1` for registration, listings, availability, borrowing, returns, ratings, notifications and administration.
