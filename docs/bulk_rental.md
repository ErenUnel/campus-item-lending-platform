# Bulk Rental — Design (Proposal)

Responsible member: İsmail Köylü (request side). Loan side: Cemşah Aksünger. Reviews and
notifications: Muhammed Ahmet Sadi Kerimi.

Status: **proposal for team review.** Nothing is built before the team agrees on this document
(target: 16 December 2026; see the Milestone 4 plan in [structure.md](../structure.md), added by
pull request #15). The questions at the end are open on purpose.

## 1. Goal

TA feedback: a borrower should be able to borrow several items in one go, and it must be clear
how reviews work for such a rental. Cemşah's proposal was to request several listings of the
**same owner** in one action and to collect **one review per participant** when the rental is
finished. This document turns that proposal into a data model and flows that keep every
existing rule, query and test valid.

In scope:

- A borrower sends one request for 2–10 listings of one owner, all for the same time period.
- The owner accepts or rejects the group as a whole; the borrower can withdraw it as a whole.
- Each listing of an accepted group gets its own loan, as today.
- When the group is finished, each participant writes one review for the whole group.

Out of scope (Milestone 4): different time periods per listing, listings of different owners,
adding or removing listings after sending, accepting only part of a group, and payment (prices
stay informational and are settled at pickup, as in `20261211100000_add_hourly_price.sql`).

## 2. Data Model

A group is a set of ordinary `borrow_request` rows. **`borrow_request` itself does not change**,
so a single request works exactly as now, and Q-01 to Q-04, the price trigger, the account
closing code and the seeds keep working without changes.

```sql
-- One row per group. The group's borrower, owner, time period and status are not stored
-- here: they are the (identical) values of its member requests (see Section 3).
CREATE TABLE public.request_group (
    group_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY
);

-- Which requests belong to which group. A request belongs to at most one group.
CREATE TABLE public.request_group_member (
    request_id BIGINT PRIMARY KEY
        REFERENCES public.borrow_request (request_id) ON DELETE RESTRICT,
    group_id BIGINT NOT NULL
        REFERENCES public.request_group (group_id) ON DELETE RESTRICT
);

CREATE INDEX request_group_member_group_id_idx ON public.request_group_member (group_id);
```

Migration: `supabase/migrations/20261217100000_add_request_groups.sql` (İsmail). Sadi's review
migration (Section 7) comes after it.

### Why a membership table and not a `group_id` column

With a nullable `group_id` column in `borrow_request`, every grouped row would repeat the
group's borrower, time period and status, so `group_id → borrower_id, start_at, end_at, status`
would hold inside `borrow_request` although `group_id` is not a key of that table: a
dependency that breaks 3NF/BCNF. Single requests would also carry a `NULL`.

With the separate tables, every relation stays in BCNF:

| Relation | Non-trivial functional dependencies | Key | Normal form |
|---|---|---|---|
| `request_group (group_id)` | none | `group_id` | BCNF |
| `request_group_member (request_id, group_id)` | `request_id → group_id` | `request_id` | BCNF |
| `borrow_request` | unchanged: `request_id →` all other columns | `request_id` | BCNF (unchanged) |

This is the standard mapping of a 1:N relationship with optional participation to its own
relation (it avoids `NULL`s). The rule that the members of a group share borrower, owner, time
period and status is a constraint *between* tables; the trigger in Section 3 enforces it.

## 3. Integrity Rules in the Database

A **deferred constraint trigger** (`DEFERRABLE INITIALLY DEFERRED`, the same technique as the
account / contact preference rule) checks each touched group at commit time. It runs after
inserts into `request_group` and `request_group_member` and after updates of
`borrow_request.status` or `borrow_request.decided_at`. At commit, every group must have:

1. between 2 and 10 member requests;
2. one borrower, one item owner, one time period (`start_at`, `end_at`) and one creation time
   (`created_at`) for all members, because the members are sent together;
3. one status and one decision time (`decided_at`) for all members.

Rows of `request_group_member` can never be updated or deleted (trigger, like `loan_event`),
so a group keeps its members for good. The application inserts a group and its members in the
transaction that sends them. The rules do not require `pending` or `now()`, so the seed scripts
can insert historical groups with past timestamps, as they do for single requests.

Rule 3 means that **any** code that changes the status of one member without the others fails
at commit. This protects the group even from paths that do not know about groups.

A prototype of these tables and triggers was applied on top of the current migrations
(PostgreSQL 16). All 44 existing tests and the demonstration seed still pass. A valid group,
a whole-group rejection, an account-closing style withdrawal and a historical seed-style group
were accepted. A group of 1, an empty group, two owners, two time periods, withdrawing one
member alone, adding another borrower's request later and deleting a membership row were
refused.

## 4. Flows (İsmail)

Lock order stays as in [structure.md](../structure.md): account → item → request → loan.
Several items are always locked in `item_id` order and several requests in `request_id` order.

| Action | What happens in one transaction |
|---|---|
| **Send** | Lock the borrower's account (`FOR SHARE`), then the listings (`FOR UPDATE`, `item_id` order). Refuse unless all listings belong to one owner who is not the borrower. Run the existing per-listing checks of `submit` for each listing (listed, active owner and category, period not in the past, covered by the windows, no booking or overdue loan, no own overlapping pending request). Insert one request per listing; the price trigger stores each `total_price` as today, and the price each row showed must still match. Insert the group and its members. Any failure saves nothing and names the listing. |
| **Withdraw** | Borrower only. Lock the members (`request_id` order); all must be `pending`; set all to `withdrawn`. |
| **Reject** | Owner only. Lock the listings, then the members; set all to `rejected` with one `decided_at`; notify the borrower (Section 7). |
| **Accept** | Owner only. Lock the listings, then the members; all must be `pending`. Run the existing acceptance checks for **every** member; if one fails, nothing is accepted and the message names the listing (the owner can then reject the group). Set all to `accepted` with one `decided_at`, call `open_accepted_loan` for each member in `item_id` order, notify the borrower, and reject the competing requests (next row). |
| **Competing requests** | After any acceptance (single or group), the pending requests that overlap an accepted period of the same item are rejected, as today. **If such a request belongs to a group, its whole group is rejected** (rule 3), and its borrower is notified. Only request rows are locked for this, in `request_id` order, as `reject_competing_requests` does today. |
| **Single-request actions on a member** | `POST /requests/<id>/accept`, `/reject` and `/withdraw` answer `409` ("This request belongs to a group; decide the group."). |

Unchanged paths that already keep groups intact (to be covered by tests):

- **Closing an account** withdraws all of the account's own pending requests and rejects all
  pending requests for its items. A group has one borrower and one owner, so all members
  change together.
- **Unlisting an item or deactivating a category** does not change requests. The owner can no
  longer accept a group that contains such a listing and rejects it instead.
- A pending group whose period has passed is shown as expired, like a single request.

## 5. Routes and Pages (İsmail)

| Method and route | Operation |
|---|---|
| `POST /requests/groups` | Send a group: repeated `item_id`, the time period, and the price each row showed |
| `POST /requests/groups/<group_id>/withdraw` | Borrower withdraws the group |
| `POST /requests/groups/<group_id>/accept` | Owner accepts the group; redirects to the group's loans (Section 6) |
| `POST /requests/groups/<group_id>/reject` | Owner rejects the group |

- **Search page (Q-03):** rows that cover the whole searched range (`is_full_match`) get a
  checkbox; *Request selected together* sends the checked rows as one group. Q-03 itself does
  not change: it already returns the owner and the full-match flag.
- **Requests page:** the members of a group are shown together, with the group's total price
  (the sum of the members' `total_price`) and the group buttons instead of per-row buttons.
- Group IDs are checked like request IDs: another account's group answers `404`; the URL
  authorization tests are extended to the new routes.

## 6. Loans (Cemşah — proposal)

- Every member keeps its own `loan` and `loan_event` rows. `loan` and `loan_event` do not change.
- New group actions that act on all loans of the group that are in the right status, in one
  transaction (listings in `item_id` order, then loans): *pick up all* and *confirm return of
  all*. The per-loan actions stay available, so one item can still be returned or cancelled
  on its own.
- A group page lists all loans of the group with their timelines.
- **A group is finished** when none of its loans is `awaiting_pickup`, `active` or
  `return_reported`, and at least one is `completed`.

## 7. Reviews and Notifications (Sadi — proposal)

Reviews, option A (proposed):

- `review.loan_id` becomes nullable and `review.group_id` (FK `request_group`, `RESTRICT`) is added.
- `CHECK (num_nonnulls(loan_id, group_id) = 1)` and `UNIQUE (group_id, author_id)`.
- The review trigger accepts a group review only from the group's borrower or owner and only
  when the group is finished (Section 6). It refuses a loan review for a loan that belongs to
  a group, so a group rental gets exactly one review per participant.
- Q-05 finds the reviewed person through the group's members when `group_id` is set.

Option B: a separate `group_review` table with the same columns, and Q-05 reads both tables
with `UNION ALL`. Both options keep `review` in BCNF; option A keeps one table and one set of
pages.

Notifications: no schema change. A group decision creates **one** notification, attached to
the group's lowest `request_id`; the inbox shows the group's size through
`request_group_member`. Per-loan transitions notify per loan as today; Cemşah's group actions
notify once per group.

## 8. Data, Queries and Tests

- **Seeds:** `seeds/availability_and_requests.py` also sends groups (about 3 % of the
  requests, in groups of 2–3 listings of one owner) and adds validation queries for rules 1–3.
  `seeds/demo_data.py` gets one finished group with its reviews, in agreement with Sadi.
- **Queries:** Q-01 to Q-04 do not change (they work per request and per loan). Q-05 changes
  only with Section 7.
- **NFR-04:** the search does not change; it is measured again on the final data.
- **Tests (request side):** send / withdraw / accept / reject a group; all-or-nothing when one
  listing fails; competing-request rejection expands to whole groups in both directions;
  single-request routes refuse members; the constraint trigger refuses mixed status, mixed
  owners or periods, groups of 1 or 11, and adding an old request; account closing keeps
  groups intact; two concurrent decisions on overlapping groups; URL authorization for the
  new routes.

## 9. Work Order

| When | Who | What |
|---|---|---|
| 16 Dec | Team | Agree on this document and the open questions |
| 17 Dec | İsmail | Pull request: migration, constraint trigger, request-side flows, pages, tests |
| 17–18 Dec | Cemşah, Sadi | Loan-side and review/notification pull requests on top of İsmail's migration |
| 19 Dec | Team | Code freeze; seeds and demonstration data updated |

## 10. Open Questions

1. Is 10 listings per group the right limit?
2. Reviews: option A or option B (Section 7)?
3. One notification per group decision, or one per member request?
4. Should the owner be able to accept only part of a group? This proposal says no: the owner
   rejects the group and the borrower sends a smaller one.
