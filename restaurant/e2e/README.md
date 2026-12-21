# Browser test

`flow.mjs` drives the whole pass in a real browser: sign in, load the floor,
sign a waiter on with a PIN, seat a walk-in, open the pad, create and select an
order, ring up a dish, dispatch it, check the tile badge, then re-check the
floor at tablet and phone widths. It screenshots every step into `shots/`.

```bash
npm i          # playwright, pinned in package.json
BASE=https://pos.example.com USER_=Administrator PASS=... \
  WAITER="Amina Otieno" PIN=4821 GUEST="Test Party" node flow.mjs
```

It writes real records. Run it against a demo site, or delete the guest's
booking, order and customer afterwards.

**Why this exists.** Four defects shipped past a full API-level suite and were
only caught here: an appended IIFE parsed as a call and blanked the floor; a
`?v=` cache-buster broke frappe's asset loader; `set_route` with a query string
raised "Page not found"; and a seated table had no customer, so the pad refused
to open an order. `node --check` and green server tests say nothing about
whether the page runs.

## The rest of the suite

| file | what it proves | how |
|---|---|---|
| `flow.mjs` | sign in, floor, waiter PIN, seat, order, dispatch, badge, responsive | browser |
| `door.mjs` | the door panel opens, a party queues, seating lands on the pad | browser |
| `checkout.mjs` | seat → dish → pay, then the table is free and the turn is on the board | browser |
| `turn_test.py` | seat → sit → pay → free, and the Table Turns report | server |
| `staff_test.py` | waiter ↔ Employee, PIN writes attendance, roster reads it | server |
| `stock_test.py` | sale → recipe → issue, idempotent, waste, restock, variance | server |
| `seats.mjs` | two parties share a table, each with its own check and waiter | browser |
| `drill2.mjs` | the handover drill: manager + two waiters by PIN + kitchen + till, in the second room, every fence, close-day lockout | browser |
| `card_shots.mjs` | the menu card: photo, name, price, `- n +` pill driving the check | browser |
| `drill.mjs` | the eight-terminal live drill (four parties, one table, split, concurrent payments) | browser |
| `rename_probe.mjs` | rename a table through the floor editor's Update Table dialog and read the record back | browser |
| `resize_probe.mjs` | resize a tile by its handle in edit mode, use Update Table, resize again, reload — the size must persist | browser |
| `update_table_probe.mjs` | Update Table opens with the record's numbers filled in, and a save that touches nothing keeps them | browser |
| `move_probe.mjs` | drag a tile's body right and back — from an unselected start and a selected one — and read `data_style` | browser |
| `delivery_drill.mjs` | a delivery end to end: rider by PIN, slot + address, kitchen ticket shows where it goes, till pays with the fee on the bill, Sales by Waiter (Room = Delivery) credits the rider — `NO_PAY=1` releases instead of paying, for a live site | browser |
| `resize_live.mjs` | resize a tile by a corner and an edge handle on a live floor, then put it back; `CORNERS=1` checks nothing covers a corner | browser |
| `menu_blank_probe.mjs` | Menu Management ends where its last card ends — no virtual-scroller spacer below | browser |
| `asset_urls.mjs` | every app script/style the floor loads, its version stamp and the CDN's cache status — bare URLs are the ones the edge serves stale after a deploy | browser |
| `overlap_probe.mjs` | a resize while another save is in flight acts at once and is saved when the flag clears — never dropped | browser |
| `resize_persists_live.mjs` | on a live floor: resize a tile, hard-reload, the size must still be there; then put it back | browser |
| `build_watch_probe.mjs` | the floor's loaded script version matches the server's and the self-reload watcher is mounted | browser |
| `revert_watch.mjs` | resize a live tile, then watch it for 20 s and log every realtime event that touches it — for "it snaps back" reports | browser |
| `pad_plus_probe.mjs` | the pad's + asks who is seating, opens Seat guest locked to the table with its seats left, and the new party's check lands in the pad with its own waiter | browser |
| `refresh_order_probe.mjs` | two overlapping occupancy refreshes: the overtaken one still resolves to the fresh map (the Release dialog reads it) | browser |
| `propagation_probe.mjs` | two screens: a seat, a seat-count change and a release each reach the other screen within 2.5 s and never revert to the older value | browser |
| `floor_shot.mjs` | screenshots for a look review on a test site: the floor with a seated party, and the pad filtered to a row of long dish names | browser |
| `menu_sells_suite.py` | server: a dish added with Maintain Stock on becomes non-stock when it joins the menu; an item with stock history is left alone | server |
| `close_day_suite.py` | server: closing the day leaves an unpaid check standing and names it — table, guest, amount | server |
| `close_whole_shift_suite.py` | server: a day opened as cashier@ banks a bill paid as geff@ too — both are listed on the closing and both reach the books. Closes the day and opens it again | server |
| `stale_marker_suite.py` | server: a customer name on a table with no check and no party is cleared by the next occupancy fetch; a seated table keeps its guest | server |
| `mpesa_suite.py` | server: an M-Pesa row needs a well-formed, unused code; cash does not; the code lands on the payment row, the receipt and the report | server |
| `mpesa_split_probe.mjs` | the till's "+ another M-Pesa payment": two amounts, two codes, two payment rows on the invoice; a missing second code is refused | browser |
| `mpesa_probe.mjs` | the till asks for the M-Pesa code, refuses without it, pays with it and stores it as the payment's reference | browser |
| `bill_total_suite.py` | server: a +/- commits the line and the check's total together (a second connection never sees one without the other); the bill's Total is the sum of its lines even over a stale stored total; a split that fails halfway leaves the check whole | server |
| `room_delete_suite.py` | server: a clean room is deleted with its tables and screens in one go (screens first — one restricted to a table links it); the delivery room, a room with sales and one with a voided check are refused with nothing taken; a table with only a voided check is never called deletable and `delete_table` refuses it in plain words; a Restaurant User is told it is a manager's job | server |
| `room_delete_probe.mjs` | the floor's trash, table and room: a clean one asks by name and Yes removes it (a room with its tables, then another room opens; a second screen loses the tab); one with sales says why it stays and offers no Yes | browser |
| `shipped_reports_suite.py` | server: the sales report doctype and both formats come from `restaurant/patches/shipped/`; a second run changes nothing; a live edit is kept and named as drift; a copy nobody touched since an older ship is rewritten; the month report renders on a closed day, the sales report over this month, for one category, and as a PDF | server |
| `whatsapp_copy_suite.py` | server: a Notification that lists WhatsApp numbers still sends its email and queues one WhatsApp copy after the commit, even when the email cannot go; the copy is the message as WhatsApp text (bold kept, table rows on one line) with the PDF as a share link that opens without a login and refuses a wrong key; the Sozuri request carries project, channel, number, bearer key and an idempotency key; sent, refused and unconfigured all show on the closing's timeline; a number in local format is refused | server |
| `slip_print_probe.mjs` | the receipt is laid out 80mm wide with nothing past the roll's edge. Its `@page` is `80mm auto` on purpose: the till's CT-S300 sizes that to the roll and cuts, so a PDF of it comes out Letter and is not measured. The day report, which has a computed height, prints as one 80mm page that wastes little roll | browser |
| `till_bank_suite.py` | server: with no bank ledger except the M-Pesa till's, the deploy makes a "Bank" ledger and sets it for Bank settlements; it picks the one real bank when there is one, leaves the setting blank when there are several, and never overwrites a chosen account; a Bank settlement's journal entry credits the till and debits the bank. Runs in one transaction and rolls back | server |
| `till_bank_probe.mjs` | the phone page and the till's Withdrawal dialog both offer Bank settlement, and one recorded at the till posts to the bank ledger | browser |
| `report_email_suite.py` | server: the Stock Ledger's Auto Email Report sends twelve plain columns in order, one line per movement with quantities, balance and value, no links, the company and dates above it; a day with no movements says so, or is skipped when only days with data are wanted; an XLSX copy is still frappe's own; the saved report queues this layout to its recipients. Runs in one transaction and rolls back | server |
| `cart_probe.mjs` | on a table whose name has a space the dish editor row (Qty, Discount, Rate) is drawn and carries the picked dish's quantity; the bill list runs down to that row with no gap, on the desk and on a narrow screen; a picked dish is tinted teal with no empty strip under it; the bin is off for a dish that has gone to the kitchen and a double-tap takes nothing off the bill | browser |
| `notice_probe.mjs` | the payment notice runs along the bottom of the till, on its footer, with a countdown that ticks; the floor and the order pad's keys end above it. Skips while the `rm_payment_due` default is empty |
| `sent_line_suite.py` | server: a line that was never fired comes off the bill; once fired, a waiter's removal is refused and the dish stays; dividing a check can still move a fired dish. Seats a check and releases the table | server |
| `bill_print_probe.mjs` | Account pressed straight after a + (held 3 s in transit) waits for it: the bill carries the tap and matches the pad; a + that never lands refuses the bill instead of printing without it | browser |
| `attribution_probe.mjs` | a bare tablet asks who seats; after the grace window Order asks again; the check is the seater's, every fired line the firer's, the timeline says so | browser |
| `perf_live2.mjs` | where the time goes on a live site: cold and warm floor, a room switch, a pad open, with each API call's time | browser |
| `day_prep.py` | local sites only: banks a shift opened on an earlier date and opens today's (run-all does this first) | server |
| `look_live.mjs` | read-only look check on a live site's Menu Management: 6px corners, flush photo, nothing overflowing, page ends at the last card | browser |
| `live_smoke.mjs` | post-deploy proof on a live site that leaves the books untouched: PIN, seat, fire, kitchen ticket, till reaches pay, then Release | browser |

Test-site helpers: `mirror_stations.py` recreates the live station accounts,
waiters and a second room on a local site; `reset_floor.py` cancels every open
check and party (refuses on a non-local site); `probe_shared.mjs` watches the
pad while a second party is seated. `run-all.sh` runs the seven suites and
prints one verdict.

```bash
BASE=https://pos.example.com PASS=... node door.mjs

docker cp restaurant/e2e/turn_test.py "$(docker compose ps -q backend)":\
/home/frappe/frappe-bench/apps/restaurant_management/restaurant_management/turn_test.py
echo 'exec(open("/home/frappe/frappe-bench/apps/restaurant_management/restaurant_management/turn_test.py").read(), globals()); run()' \
  | docker compose exec -T backend bench --site pos.example.com console
```

Both server suites clean up after themselves and raise on failure, so a green
run ends with `ok` and a red one ends with a traceback.

`cleanup.py` removes what the browser suites leave behind — parties, bookings,
the test waiter and its employee record. It never cancels a submitted invoice:
it reports them and leaves the decision to a person.

**`checkout.mjs` takes a real payment.** It submits a POS Invoice, which lands
in the books — on a client's site that is a fake sale on their ledger. It
refuses to run against a non-local `BASE` unless `ALLOW_REAL_SALE=1`, and the
invoice it creates has to be cancelled afterwards. The browser tests do not
clean up after themselves; the server suites do.

`staff_test.py` needs hrms; without it every check but the first is skipped.
