# Bulk Rental — Design (Request Side Built)

Responsible member: İsmail Köylü (request side). Loan side: Cemşah Aksünger. Reviews and
notifications: Muhammed Ahmet Sadi Kerimi.

Status (21 December 2026): **the request side is built** (Sections 2–5). The migration
`supabase/migrations/20261221090000_add_request_groups.sql` adds the tables and triggers of the
prototype; sending, withdrawing, accepting and rejecting a group, the lock set of Section 4.1 and
one notification per group (Section 7) are in `services/borrow_requests.py`, and the tests are
in `tests/test_request_groups.py`. The mobile app decides and withdraws groups too (Section 5). Each listing of an accepted group gets its own loan and its
own reviews, as for single requests. **Not built yet:** the group loan actions and group page
(Section 6), one review per group (Section 7, reviews) and groups in the seed scripts
(Section 8). On 19 December the team had decided to keep bulk rental as a design; on
21 December İsmail built the request side before the code freeze.

Revision of 19 December 2026, after Cemşah's review:

- Section 4: a decision now collects every affected request into one lock set and locks it in
  one `request_id`-ordered statement, so concurrent decisions cannot deadlock.
- Section 3: new rule 4, the members of a group are for different listings.
- Sections 4 and 7: account closing and competing-request rejection send one notification per
  group, like a group decision.
- The prototype is now part of this pull request (`docs/bulk_rental_prototype/`, Section 3).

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
so a single request works exactly as now, and Q-01 to Q-04, the price trigger and the seeds
keep working without changes. Account closing keeps its status changes and only groups its
notifications (Section 4.3).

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

Migration: a new file in `supabase/migrations/` (İsmail), based on
`docs/bulk_rental_prototype/prototype.sql`. Sadi's review migration (Section 7) comes after it.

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
3. one status and one decision time (`decided_at`) for all members;
4. a different listing (`item_id`) for every member: the same listing cannot appear twice in
   one group.

Rule 4 is checked by the trigger and not with a `UNIQUE (group_id, item_id)` constraint,
because that would need a copy of `item_id` in `request_group_member`. The copy would add the
dependency `request_id → item_id` to that table, and it would have to stay equal to
`borrow_request.item_id`. The send flow also refuses a repeated listing in the form (`400`), so
the trigger is the safety net for seeds and manual SQL.

Rows of `request_group_member` can never be updated or deleted (trigger, like `loan_event`),
so a group keeps its members for good. The application inserts a group and its members in the
transaction that sends them. The rules do not require `pending` or `now()`, so the seed scripts
can insert historical groups with past timestamps, as they do for single requests.

Rule 3 means that **any** code that changes the status of one member without the others fails
at commit. This protects the group even from paths that do not know about groups.

**Prototype** (`docs/bulk_rental_prototype/`). It is not a migration and is never applied to
the shared database:

- `prototype.sql` contains these tables and triggers.
- `check_rules.py` runs the scenarios below and the locking check of Section 4 on a scratch
  database that has the current migrations and `seeds.demo_data`. How to run it is described at
  the top of the file.

Results on `main` at commit `8f41e52` with the prototype applied (PostgreSQL 16):

- All 44 existing tests and the demonstration seed still pass.
- **Accepted:** a valid group, a whole-group rejection, an account-closing style withdrawal and a
  historical seed-style group.
- **Refused:**
  - a group of 1 and an empty group;
  - two owners or two time periods;
  - the same listing twice;
  - withdrawing one member alone;
  - adding another borrower's request later;
  - deleting a membership row.
- **Locking check (Section 4.1)**, run four times:
  - locking per listing ended in a deadlock every time;
  - the single lock set finished both acceptances every time and rejected the competing group
    as a whole.

## 4. Flows (İsmail)

Lock order stays as in [structure.md](../structure.md): account → item → request → loan.
Several items are always locked in `item_id` order.

### 4.1 Locking requests: one lock set per transaction

With groups, a competing request can bring along members that are on **other listings**. If
each listing's competing requests were locked separately, every single lock statement would be
in `request_id` order, but the whole transaction would not be. Two decisions can then wait for
each other.

Example of the deadlock this prevents:

- A borrower has a pending group with request 21 for listing A and request 22 for listing B.
- In two browser tabs, the owner accepts at the same moment request 30 for A and request 31
  for B. Both overlap the group's period.
- Transaction 1 locks A, then the competing request 21, then its group partner 22.
- Transaction 2 locks B, then the competing request 22, then its group partner 21.
- Each one waits for a row that the other already holds.

The prototype's locking check reproduces this deadlock (Section 3).

Therefore every request-side transaction locks its requests in **one statement**:

1. Lock the listings involved (`FOR UPDATE`, `item_id` order), as today.
2. Collect the lock set:
   - the requests being decided;
   - for an acceptance, every pending request of the same listings that overlaps an accepted
     period;
   - **all members of every group** that such a request belongs to.
3. Lock the whole set in `request_id` order, and keep it for the rest of the transaction. No
   later statement locks another request.
4. Check again after the lock:
   - The requests being decided must still be `pending`; otherwise the transaction answers
     `409` and saves nothing.
   - Competing requests that are no longer `pending` (withdrawn meanwhile) are skipped.
     Because of rule 3, a group is always skipped or rejected as a whole.

Steps 2 and 3 are one statement. The CTEs collect the set without locking anything, and the
final `SELECT … ORDER BY request_id FOR UPDATE` locks it:

```sql
WITH decided AS (
    SELECT unnest(%(decided_ids)s::bigint[]) AS request_id
), competing AS (
    SELECT other.request_id
    FROM public.borrow_request AS accepted
    JOIN public.borrow_request AS other
        ON other.item_id = accepted.item_id
        AND other.start_at < accepted.end_at AND other.end_at > accepted.start_at
    WHERE accepted.request_id IN (SELECT request_id FROM decided)
        AND %(is_acceptance)s
        AND other.status = 'pending'
        AND other.request_id NOT IN (SELECT request_id FROM decided)
), lock_set AS (
    SELECT request_id FROM decided
    UNION
    SELECT request_id FROM competing
    UNION
    SELECT partner.request_id
    FROM competing AS c
    JOIN public.request_group_member AS m ON m.request_id = c.request_id
    JOIN public.request_group_member AS partner ON partner.group_id = m.group_id
)
SELECT br.request_id, br.borrower_id, br.status, gm.group_id
FROM public.borrow_request AS br
LEFT JOIN public.request_group_member AS gm ON gm.request_id = br.request_id
WHERE br.request_id IN (SELECT request_id FROM lock_set)
ORDER BY br.request_id
FOR UPDATE OF br;
```

**Why the set cannot grow after step 2.**

- A new competing request needs the lock of its listing (`submit` locks the item
  `FOR UPDATE`), and the deciding transaction already holds the locks of those listings.
- Group membership never changes (Section 3).

So the set read in step 2 is complete. It can only shrink, by a concurrent withdrawal, and
step 4 handles that.

**The other paths already follow the same rule.**

- Withdrawing a group locks its members in one statement.
- Account closing locks the account's items and then all its pending requests in one
  `request_id`-ordered statement (`lock_pending_requests`). A group has one borrower and one
  owner, so that set always contains whole groups.

### 4.2 Actions

| Action | What happens in one transaction |
|---|---|
| **Send** | Lock the borrower's account (`FOR SHARE`), then the listings (`FOR UPDATE`, `item_id` order). Refuse a repeated listing (`400`) and refuse unless all listings belong to one owner who is not the borrower. Run the existing per-listing checks of `submit` for each listing (listed, active owner and category, period not in the past, covered by the windows, no booking or overdue loan, no own overlapping pending request). Insert one request per listing; the price trigger stores each `total_price` as today, and the price each row showed must still match. Insert the group and its members. Any failure saves nothing and names the listing. |
| **Withdraw** | Borrower only. Lock the members (one statement, `request_id` order); all must be `pending`; set all to `withdrawn`. |
| **Reject** | Owner only. Lock the listings, then the members (one statement); set all to `rejected` with one `decided_at`; one notification (Section 7). |
| **Accept** | Owner only. Lock the listings, then the lock set of Section 4.1 (members plus competing requests and their groups). All members must be `pending`. Run the existing acceptance checks for **every** member. If one fails, nothing is accepted and the message names the listing; the owner can then reject the group. Otherwise: set all members to `accepted` with one `decided_at`; call `open_accepted_loan` for each member in `item_id` order; notify the borrower once; reject the competing requests (next row). |
| **Competing requests** | After any acceptance, single or group, the pending requests that overlap an accepted period of the same listing are rejected, as today. **If such a request belongs to a group, its whole group is rejected** (rule 3). The borrower gets one notification per group (Section 7). The rows are already locked by the lock set, so `reject_competing_requests` only updates them; it no longer takes locks of its own. A single acceptance uses the same lock set, with only the accepted request as the decided request. |
| **Single-request actions on a member** | `POST /requests/<id>/accept`, `/reject` and `/withdraw` answer `409` ("This request belongs to a group; decide the group."). |

### 4.3 Existing paths

**Account closing: one change.** Closing an account (by its owner or by an administrator, both
in `AccountService._deactivate`):

- withdraws all of the account's own pending requests;
- rejects all pending requests for its items.

A group has one borrower and one owner, so its members always change together and rule 3 holds.
`decided_at` is the same `statement_timestamp()` for all of them. Only the notifications must
change. Today `_deactivate` creates one notification **per rejected request**.

- `reject_incoming_pending_requests` will also return each row's `group_id`.
- `_deactivate` will notify once per group, through the same helper as the request flows
  (Section 7).
- A test checks that closing an account with a pending incoming group of three creates exactly
  one notification.

**Unchanged:**

- **Unlisting an item or deactivating a category** does not change requests. The owner can no
  longer accept a group that contains such a listing and rejects it instead.
- **A pending group whose period has passed** is shown as expired, like a single request.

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
- **Mobile app:** `/api/v1/requests` rows carry the group fields, and the app's *Talepler*
  tab shows *Hepsini kabul et / reddet / geri çek* on the group's first row instead of the
  single buttons. `POST /api/v1/requests/groups/<group_id>/{accept,reject,withdraw}` call the
  same service functions as the web routes (tested in `tests/test_mobile.py`). Groups are
  sent from the web search page only.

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

Notifications: no schema change.

- Every request-side path that decides a group creates **one** notification for it, attached to
  the group's lowest `request_id`:
  - a group decision;
  - the rejection of a competing group;
  - the rejection caused by account closing.

  The inbox shows the group's size through `request_group_member`.
- One helper, `notify_request_decisions(rows)`, implements this in all three places. It takes the
  rows a path decided, with their `group_id`, and creates one notification per group and one per
  single request. Single requests are notified exactly as today.
- Per-loan transitions notify per loan as today. Cemşah's group actions notify once per group.

## 8. Data, Queries and Tests

- **Seeds:** `seeds/availability_and_requests.py` also sends groups (about 3 % of the
  requests, in groups of 2–3 listings of one owner) and adds validation queries for rules 1–4.
  `seeds/demo_data.py` gets one finished group with its reviews, in agreement with Sadi.
- **Queries:** Q-01 to Q-04 do not change (they work per request and per loan). Q-05 changes
  only with Section 7.
- **NFR-04:** the search does not change; it is measured again on the final data.
- **Tests (request side):**
  - send, withdraw, accept and reject a group;
  - all-or-nothing when one listing fails;
  - competing-request rejection expands to whole groups, in both directions;
  - single-request routes refuse members;
  - the constraint trigger refuses mixed status, mixed owners or periods, the same listing
    twice, groups of 1 or 11, and adding an old request;
  - account closing keeps groups intact and sends one notification per group;
  - two concurrent acceptances whose competing requests are in one group (Section 4.1) both
    finish without a deadlock;
  - URL authorization for the new routes.

## 9. Work Order

Step 2 is done (see Status). The remaining steps:

| Step | Who | What |
|---|---|---|
| 1 | Team | Answer the open questions (Section 10) |
| 2 | İsmail | Request-side pull request: migration from `docs/bulk_rental_prototype/prototype.sql`, the lock set of Section 4.1, flows, pages and tests |
| 3 | Cemşah, Sadi | Loan-side and review/notification pull requests on top of step 2 |
| 4 | Team | Seeds and demonstration data with groups; NFR-04 measured again |

## 10. Open Questions (for the implementation)

1. Is 10 listings per group the right limit?
2. Reviews: option A or option B (Section 7)?
3. One notification per group in every path (Section 7), or one per member request?
4. Should the owner be able to accept only part of a group? This proposal says no: the owner
   rejects the group and the borrower sends a smaller one.
