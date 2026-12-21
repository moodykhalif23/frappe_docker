# frappe_docker fork — Restaurant POS kit

Fork of frappe/frappe_docker carrying a one-click restaurant POS deploy
(ERPNext v16 + alphabit-technology's `restaurant_management`). Everything
specific to this fork lives in `restaurant/` — start with
[restaurant/README.md](restaurant/README.md) for the user-facing story.
This file is the working knowledge for developing and debugging it.
[restaurant/OPERATIONS.md](restaurant/OPERATIONS.md) is the behavioural spec —
how a real restaurant runs, and which of those rules the app still breaks.

## Start here

`docs/HANDOFF.md` — what is live for Etham right now, how to reach the server,
what is shipped and what is deliberately not. Read it before touching anything.

## Layout

- `apps-restaurant.json` — apps baked into the image (erpnext pinned + restaurant app), fed to `images/layered/Containerfile` as the `apps_json` build secret.
- `patch-restaurant.dockerfile` — post-build layer applying all app fixes; `FROM custom-erpnext:<tag>` onto itself and re-tags.
- `restaurant/deploy.sh` — the one-click. Re-runnable; every step skips what exists.
- `restaurant/demo_seed.py` — bootstrap()/seed()/seed_inventory()/simulate()/sell_one()/backflush()/layout_floor(). Environment-agnostic: discovers or creates company, room, POS profile, warehouse; can complete the setup wizard headlessly.
- `restaurant/patches/` — multi-line source patches COPY'd + appended by the patch dockerfile (sed handles only one-liners).

## Iron rules (each learned the hard way)

1. **Verify fixes inside the image**, never by reading the dockerfile or a live container: `docker run --rm custom-erpnext:<tag> grep -c <fix> <file>`. Live-container seds evaporate on the next `compose up`; a sed that doesn't match exits 0 silently.
2a. **The bake verifies itself.** `restaurant/PATCH_MANIFEST` lists, per file,
   a marker each patch must leave behind; `restaurant/patches/assert_markers.py`
   runs as the LAST dockerfile step and fails the build if any is missing. This
   exists because a guard that matches the wrong thing skips *silently* and the
   bake still goes green — it has shipped stale code twice (`grep -q
   restaurant_manage` matching `restaurant_management`, and a guard that could
   not tell an old build of its own block from the current one). When you add a
   patch, add its marker to the manifest. If the build fails here, fix the
   patch — do not delete the manifest line.
   For blocks appended to a file, prefer `restaurant/patches/_patchlib.py`:
   `block()` derives the marker from a hash of the content, so editing the asset
   forces re-application and a stale copy cannot survive; `once()` asserts its
   post-condition. Guard on something ONLY the applied patch produces — never a
   label the new content also contains.

2. **Every patch step must be idempotent** — the patch dockerfile builds FROM its own output, so steps run again on every rebake. Guard appends with `grep -q` on a *distinctive* token: `grep -q restaurant_manage` once matched `restaurant_management` and silently skipped a patch.
   Mind the strip step too: appended blocks are cut and re-appended every bake, so **anything a
   later patch appends after them is cut as well** — a helper `def` appended to the end of
   `table_order.py` vanished on the first rebake while its guard marker (inside the class) stayed,
   and every check open died with `NameError`. Insert helpers at the module head, and guard each
   edit of a file by its own token.
   And when a patched block *changes*, the guard must recognise the **previous bake's output** and
   upgrade it — the base image already carries the old block, so "already applied → exit" freezes
   the old text forever (the M-Pesa refusal stayed a dialog for two bakes this way).
3. **Site name must equal the public domain** (`SITE=pos.example.com`). The nginx template rewrites the `Origin` header to the site name and frappe's websocket auth requires `Host == Origin` — mismatch = "Invalid origin", dead realtime/kitchen display. For local work use `SITE=pos.localhost` — **and** the websocket service must be able to `fetch("http://<site name>/api/...")` to authenticate each socket (it uses the rewritten Origin as the URL). Public domains resolve via real DNS; `*.localhost` needs `restaurant/compose.localhost.yaml` (deploy.sh adds it to COMPOSE_FILE automatically: frontend gets the site name as a network alias + nginx listens on :80). Never add that override on a public deployment — the alias would shadow real DNS and break the https auth fetch. Symptom of missing override: browser console shows `Error connecting to socket.io: Unauthorized: TypeError: fetch failed`, nothing on the floor live-updates.
4. Rebuilding from `apps-restaurant.json` alone produces an **unpatched** image — always follow with the patch dockerfile build. `deploy.sh` does both.
5. Commits: single-concern, author `moodykhalif23 <brian@sozuri.net>`, never add an AI co-author.
7. **Pin what you build on.** `restaurant/PINNED_APPS` records the exact
   erpnext and hrms tags and the restaurant app's commit; `assert_pins.py` runs
   first in the patch dockerfile and fails the bake on any mismatch. The
   restaurant app tracks a **tagless master**, and bench clones with `--branch`,
   which will not accept a bare SHA — so master is asserted rather than pinned.
   If upstream moves, the build stops with the old and new commits: review the
   diff (our patches anchor on exact source), re-test, then update PINNED_APPS.
   To get a real pin, fork the app, tag the commit and point
   `apps-restaurant.json` at the fork.

8. **Editing `apps-restaurant.json` does not bust the build cache.** It is
   mounted as a BuildKit *secret*, and secrets are excluded from the cache key,
   so `bench init` is reused and the new pin never lands — the build succeeds,
   takes long enough to look real, and the image still holds the old version.
   Pass the layered Containerfile's `CACHE_BUST` arg, which exists for this and
   is interpolated into the `bench init` RUN:
   `--build-arg CACHE_BUST=<pin>-<date>`. `--no-cache-filter builder` does
   *not* do it — it was tried and the builder layer was still reused.
   Confirm in the image afterwards, reading the app rather than the manifest:
   `docker run --rm --entrypoint bash custom-erpnext:<tag> -lc \
   'grep -m1 version apps/hrms/hrms/__init__.py'`. `assert_pins.py` is the
   backstop — it fails the patch bake when the image disagrees with
   `PINNED_APPS`.

9. **Move erpnext and hrms together.** hrms from v16.5.1 writes
   `Accounts Settings.repost_allowed_types` during install; erpnext only grew
   that field later, so an old erpnext under a current hrms dies with
   `AttributeError: repost_allowed_types` at `install-app`. Pinning hrms *down*
   to dodge it strands the stack a year behind — pin both to a current pair
   instead. `restaurant/PINNED_APPS` is the single source of truth and
   `deploy.sh` reads the frappe pin from it; its `CACHE_BUST` is the hash of
   that file plus `apps-restaurant.json`, so a pin change can no longer be
   silently ignored by the build cache.

10. **frappe is pinned to a tag, not `version-16`.** The tag names the app
   clone *and* the `frappe/build` + `frappe/base` image tags, so a rebuild a
   year from now reproduces this image instead of picking up whatever
   `version-16` points at that day.

6. **Flatten the image every few bakes.** The patch dockerfile builds `FROM`
   its own output, so each bake adds ~50 layers. Past roughly 480 the overlayfs
   mount option string exceeds the kernel limit and *every* build fails with
   `mount source: "overlay" ... err: no such file or directory` on an arbitrary
   early step. Running containers keep working and pruning the build cache does
   not help, so it reads as cache corruption — it isn't. Check with
   `docker inspect custom-erpnext:v16.6.0 --format '{{len .RootFS.Layers}}'`
   and run `restaurant/flatten-image.sh` (export/import to one layer, config
   carried across).

## v16 traps in the restaurant app (all patched here; details in restaurant/README.md)

- Doctype typo `Sales Taxes And Charges` + nonexistent column `amount` (→ `tax_amount`) in `table_order.py`.
- `aggregate()` crashes on `NULL` totals — None-guards added.
- Desk **page scripts run in a closure** in v16: the page's `var RM` never reaches `window`, but every class asset file reads `RM` globally → blank floor. Fixed with `window.RM = ...`. Same trap for the page's `const [TRANSFER, UPDATE, DELETE, INVOICED, ADD, QUEUE, SPLIT, ...]` — the class files read them globally, so realtime handlers died with `ReferenceError: ADD is not defined` (symptom: +Table/+Room saves to DB but the floor never updates). Exported to `window` in the patch layer.
- **v16 validates link fields before any doc hook fires** (both insert and save paths, see `frappe/model/document.py`) — `before_insert` is too late to fix up a link. Intercept by overriding the controller's `insert()`/`save()` (see `restaurant/patches/restaurant_booking_append.py`).
- `Restaurant Booking`/`Table Order` grant only `Restaurant Manager`/`Restaurant User` roles — System Manager alone gets Permission Error, which also aborts the floor/order-pad JS init. `seed()` grants the roles to staff users.
- `TableOrder.send` is a **@property** — attribute access fires kitchen dispatch; calling it throws `'dict' object is not callable` (a sync payload also lands on the instance as `.send`).
- **`api.call` calls the method only when `args` is sent.** Without `args`,
  `restaurant_management.api.call` returns `getattr(doc, method)` *uncalled* — upstream leaned on
  `@property` for that. A `frappeHelper.api.call` to a real method must pass `args: {}`. When
  `fix_table_delete.py` made `_delete` a method it fixed only the table's caller, and the room's
  Delete silently stopped deleting. Turning a property into a method: find every caller.
- **frappe's delete counts every linked row, whatever its status** — cancelled checks and released
  seatings included, so "release it, then delete it" can never work. A table or room with anything
  on record stays (rename it); a room goes only together with its tables. `house.table_blockers`/
  `delete_table` and `room_blockers`/`delete_room` ask frappe's own `get_linked_docs` first
  (`_floor_links`), so the trash never calls something deletable and then throws the raw link error.
- POS Settings must be in "POS Invoice" mode (v16 defaults to Sales Invoice mode, blocking the app's billing); UOM `Nos` allows fractions for by-the-glass recipes (production: use a dedicated fractional UOM instead).
- The order pad's catalog comes from **`POS Profile.restaurant_menu`** (app custom field) — unset means an empty menu no matter what the Restaurant Menu contains. The Veg/Non-Veg tabs filter on `Item.item_type`. `seed()` sets both.
- v16 renamed `get_item_details`' kwarg `args`→`ctx` — unpatched, every add-to-cart 500s and the cart silently stays at 0.
- Kitchen/Bar production-center boards are **empty until an order is dispatched** — and dispatching is a **double-click** on the pad's green Order button (single click does nothing by design).

- **Restaurant Permissions are an empty whitelist.** `Restaurant Settings.restaurant_access()`
  filters rooms, tables, order counts and `can_access()` through the `Restaurant Permission`
  table for anyone without System Manager / Restaurant Manager — and nobody ever fills that table
  in, so a station holding only `Restaurant User` saw a floor with **no rooms**, a pad that
  died before its menu loaded, and `Cannot read properties of undefined (reading 'select')`.
  It is why the stations were first given Restaurant Manager (which let them delete tables).
  `floor_visibility.py` makes an empty table mean "unrestricted"; the fences stay on DocPerms.
- **Deleting a waiter poisons the books.** `waiter` is a Link on POS Invoice, and closing
  the day re-saves every invoice during consolidation, so one deleted waiter = the shift can
  never bank — and erpnext rolls the closing entry back then fails to comment on it, so the
  till only ever saw the *masking* `Could not find Reference Name: POS-CLO-…`. The waiter
  controller now refuses the delete (`waiter_not_deletable.py`) and `close_day` restores a
  missing waiter (inactive) before it banks.
- **A closing banked only the opener's bills.** erpnext's `build_invoice_query` takes the bills whose `owner` is
  the shift's user, and `validate_pos_invoices` turns the rest away. The pad bills into the profile's one shift
  under whatever login is at the till, so a bill paid as geff@ on a day cashier@ opened was never banked. It stayed
  a POS Invoice with no Sales Invoice behind it, missing from the closing slip and the ledger, while the till's day
  summary (which counts by profile) showed it. Etham had 83 such bills between 8 Sep and 14 Nov.
  `closing_whole_shift.py` drops both owner checks. The profile and the shift's time window still decide what a
  closing takes, so bills stranded before the fix stay out. `restaurant/bank_stranded_bills.py` banks them in the
  bench console, one Sales Invoice per day dated that day: `run()` lists, `run(apply=1)` banks, and cancelling a
  day's POS Invoice Merge Log undoes it. `close_whole_shift_suite.py` opens as cashier@ and pays as geff@.
- **The Order button trusts a stale server count.** `TableOrder.order()` and the button badge read
  `data.products_not_ordered`, computed by the server when the check was last fetched. On a freshly
  opened pad it is 0 until the next realtime sync, so the button sits disabled and a double-click is
  a silent no-op — every time on the live site (internet latency), never locally (the sync wins the
  race). `order_counts_locally.py` counts the check's own unsent lines. Any "works locally, not
  live" pad symptom: suspect a server-computed field the client reads before the sync lands.
- **A `field:` autoname silently undoes edits to that field.** `Restaurant Object` is named by
  `description` (clean names), and frappe's `_sync_autoname_field()` resets the field to the docname
  on every save of an existing record — so "Update Table" saved the seats and threw the new name
  away with no message. Renaming is an explicit `frappe.rename_doc` (plus the plain-copy `room`
  columns that Link fields do not update); `rename_on_description.py` does it inside `save()`.
- **`desk_form.accept` treats a missing key as blank.** Every field on the Desk Form is written
  onto the document from the posted `data`; a field the client did not send becomes None. Save a
  dialog before its values have loaded and you wipe the record (Update Table set seats to 0).
  `desk_form_partial_save.py` skips unsent fields on update — new records still take every field.
- **A Desk Form blanks its numeric fields on open.** frappe's `FieldGroup.make()` applies field
  defaults after the record loads, and `get_field_default_value` returns an empty default for
  numeric fields (it drops it for text). The app's forms bind controls to the record, so the
  loaded number is overwritten with null before the user sees it — then posted back as null.
  `form_keeps_record_values.py` re-applies the record's values after `make()`.
- **The card list is clusterize'd for a one-column list.** `ProductItem.init_clusterize` renders 40
  rows × 4 blocks = 160 cards and pads the rest with a spacer sized one-card-per-row; under the
  four-column grid that is a screenful of blank and dishes 161+ only appear after scrolling through
  it. Hiding the spacer in CSS would lose those dishes — `all_cards.py` renders every dish fetched,
  and one `LIMIT` (1000) governs both `rows_in_block` and the fetch's `page_length` (upstream: 400).
- **`synchronize_order_data` belongs to the pad.** The order pad handles that realtime channel
  expecting an order payload; publishing anything else on it (a "table freed" note) threw
  `Cannot read properties of undefined (reading 'order')` at payment. Fork events get their own
  channel (`rm_table_freed`) and `seats.js` listens for them.
- **An overlay that repaints from a cache will undo a fresh render.** `RM_seats` paints seats and
  party badges on every tile render from its occupancy map; upstream's tile re-renders from the
  realtime payload, and the overlay then stamped the *old* seats and badges back until the poll —
  "the floor needs a refresh". Any table event now marks that table stale (skipped in paint until
  fresh occupancy lands), refetches at once, and responses are sequence-ordered — and an
  overtaken `refresh()` resolves to the *newer* request's result, never the old map (the Release
  dialog read "nothing held" off a stale hand-back). Publish events that
  trigger a refetch with `after_commit=True`.
- **Two payloads build a kitchen ticket.** The board's own fetch (`get_command_data`) and
  the one pushed at dispatch (`TableOrder.send` rows) — a field added to one is missing from
  the other, and upstream's `table_info` returns a one-item *tuple*. Patch both or the
  ticket says `undefined` until the board reloads.

## Kit features (added by this fork, shipped via the patch layer)

- **Guest order tracker**: `/assets/restaurant_management/order-status.html?order=<Table Order name>` — no login; polls `restaurant_management.api.order_status` (allow_guest) every 5s and shows per-item progress (Sent → Preparing → Ready → Served). Exposes item names/qty/status only. Order names are sequential — treat links as semi-private; add a token before offering it publicly.
- **Seats, not tables**: occupancy is counted in seats. A party is one
  `Restaurant Booking` carrying its covers and its waiter; a table's free seats
  are `no_of_seats` less the covers on it. Two parties can share a six-top, each
  with its own `Table Order` (`Table Order.booking` links them) and its own
  server, so *Sales by Waiter* splits a shared table correctly. The tile reads
  `5/6` with a badge per party (`AT·2`, `MT·3`); the old single `d-waiter-badge`
  is the **section** and now shows only on a table nobody is sitting at. Server
  side is `house.table_occupancy/table_seats/parties/add_covers/claim_party/
  release_party`; the floor is `restaurant/patches/seats.js`. Requires
  `Restaurant Settings.multiple_pending_order = 1` — `ensure_custom_fields()`
  sets it, and without it the app refuses a second check on a table.
- **The counter is opened by hand**: with no open shift the pad used to fall
  through to erpnext's `create_opening_voucher()`, so the first waiter to ring a
  dish opened the drawer with an uncounted float. `house.open_day()` + an "Open
  day" button now do it deliberately, per mode of payment; billing refuses until
  then. `close_day()` banks the shift **and sweeps**: every table's waiter is
  cleared and every party still sitting is closed, because sections and parties
  are shift-long. That sweep is why leftover `W` badges used to survive the night.
- **Deliveries**: `Restaurant Settings.delivery_room` names the room whose slots are deliveries
  (`house._ensure_delivery()` creates *Delivery* + 3 slots, a *Delivery Charges* income account and one
  `RM Delivery Charges` record — the admin sets `default_rate`, nothing is hard-coded). `seat_walkin`
  flags a check seated there (`is_delivery`, `delivery_notes` = address · phone, `charge_amount` = fee);
  `delivery_ticket.py` books the fee to the account at `make_invoice`, makes `get_delivery_address`
  fall back to the typed text, and adds `is_delivery/customer/delivery_address` to **both** ticket
  payloads. Riders are `Restaurant Waiter`s; *Sales by Waiter* has a Room filter for their commission.
- **Attribution**: no anonymous transaction. `seat_walkin` requires a verified waiter (PIN or
  token); the pad's Order goes through `house.dispatch(order, waiter, token)`, which stamps
  `Order Entry Item.waiter` on every fired line and adds a timeline comment. The tablet asks the PIN
  again after `Restaurant Settings.waiter_recheck_seconds` (blank = 90; 1 = every time) via
  `RM_waiter.confirm()`. *Sales by Waiter* credits the check owner or the line firer.
  The pad's + and a dish tapped with no check both open Seat guest locked to the table
  (`RM_host_stand.open_for`, `pad_plus_seats.py`) — upstream's `add_order` made anonymous checks.
- **M-Pesa by code**: an M-Pesa payment row must carry the customer's 10-character confirmation
  code, unused before — asked for on the pay form (`mpesa_code.py`), enforced and stored as
  `Sales Invoice Payment.reference_no` in `make_invoice` (`mpesa_reference.py`), printed on the
  receipt, listed by the *M-Pesa Payments* report. Mode detection is the name matching `m-?pesa`.
  Several transactions on one bill: the form's "+ another M-Pesa payment" sends a list of
  `{amount, code}` for the mode and `make_invoice` writes one payment row per code (the amounts
  must add up; a repeated code is refused). erpnext accepts several rows of one mode; the closing
  entry groups by mode.
  A Script Report's folder **must be `frappe.scrub(report_name)`** — "M-Pesa Payments" is
  `m_pesa_payments`, not `mpesa_payments` — and a suite must open it through
  `frappe.desk.query_report.run`, not by importing the module, or the desk finds what the test never did.
- **A dish on the menu is never a stock item.** The Item form defaults *Maintain Stock* on; a dish
  made there and put on the menu is refused at the till by erpnext's POS stock check (nothing in the
  warehouse). `Restaurant Menu.on_update` (`menu_hook.py` → `house.menu_sells_without_stock`)
  switches joining dishes with no stock history to non-stock; `ensure_custom_fields()` sweeps at deploy.
- **Menu item editor**: Menu Management screen has a "New Item" button and tapping a card's price pill opens an edit dialog (name, category, price, Veg/Non-Veg, photo). Backed by `restaurant_management.api.upsert_menu_item`/`get_menu_item` (appended via `restaurant/patches/api_append.py`); writes land on Item / Item Price / Restaurant Menu, so frappe stays the system of record.
- **Month and sales reports**: *Etham Month Report* prints a closed day's whole month (it hangs on
  POS Closing Entry), and the custom doctype *Etham Sales Report* prints any date range, for all
  categories or one item group and its sub-groups. Both were made on live on 27 Nov 2026 and now
  sit in `restaurant/patches/shipped/`. `house.ensure_shipped_print_formats()` creates them where
  they are missing and rewrites a copy only if nobody touched it since the repo last wrote it; the
  hash of what was written is kept as the default `rm_shipped_print_format::<name>`. A copy someone
  changed on live is left as it is and the deploy log says `ENSURE drift:` with its name. Copy it
  back into `shipped/` before the next deploy, or the repo and live keep different reports.

- **Till withdrawals**: money taken out of a till is a `Till Withdrawal`, recorded on `/till-withdrawal` (paste the
  M-Pesa SMS) or at the till under Day › Record a till withdrawal. It posts a journal entry that credits the till's
  account, and the close takes it off the expected balance. Anything taken out without being recorded shows as SHORT on the daily report. Etham went 56 days with a short M-Pesa line and recorded no withdrawals at all. A *Bank settlement* posts to `Restaurant Settings.rm_tw_bank_account`. Etham's chart had no bank ledger, because the
  only Bank-type account was the M-Pesa till itself and that is also the company's default bank account. So
  `_ensure_till_withdrawal_accounts` sets the one bank ledger that is not a till's, or creates `Bank - <abbr>` when
  there is none. With several it leaves the field blank, which hides the option. It never overwrites a chosen account.

- **Email notifications also go to WhatsApp**: `whatsapp.py` replaces frappe's Notification controller through
  `override_doctype_class`. An Email notification with numbers in `rm_whatsapp_to` queues `whatsapp.deliver`
  after the commit, and it does this before the email is sent, so a broken email account cannot stop it. Sam
  reads WhatsApp and not email, which is why it has to work this way round. The message is the email body turned
  into WhatsApp text. The print attachment travels as frappe's own share link (`download_pdf?…&key=`, a
  Document Share Key valid for 7 days), because Sozuri sends documents only by public URL. That link is built
  inside the request, since `get_url()` takes https from Caddy's `X-Forwarded-Proto` and a background job would
  produce `http://<site>`. The Sozuri project, key and channel are on Restaurant Settings. Every result, sent,
  refused or unconfigured, shows as a comment on the document. The live daily report is a Notification that was
  made on live and is not in this repo.

- **The stock ledger by email**: it goes out every night, from frappe's `daily_maintenance` job a little after
  midnight. It is a frappe Auto Email Report named "Stock Ledger", and it was made on live, so the recipients are not
  in this repo. `report_email.py` replaces that doctype's controller through `override_doctype_class` and builds the
  email itself for any report listed in its `COLUMNS`. Frappe's own layout sends 23 columns with every item and
  voucher as a blue link, and its PDF drops whatever does not fit the page. Ours sends twelve columns as plain text
  with inline styles, and a day with no movements says so instead of arriving as an empty table. The record's filters
  must carry `valuation_field_type: "Currency"`. The desk sets that filter from the report page, and without it the
  rate column has no type and prints as raw text. A report that is not in `COLUMNS`, and any format other than HTML,
  still goes through frappe's code.

- **The bill panel on the pad**: `cart.css` lays it out as a flex column, so the bill list runs down to the dish
  editor row. Upstream sizes the list with `calc(100% - 400px)` and pins the editor row at `bottom: 265px`, which left
  70px blank between them. The editor row (Qty, Discount, Rate and the bin) was looked up with a jQuery id selector
  built from the table's name, so on a table called "Table 9" it was never drawn and the number pad had nothing to
  type into. `id_selector_spaces.py` had fixed three of those lookups and missed this one. A picked dish is a teal row
  now, because upstream's grey one kept an empty padded box under it. Page styles stay in the browser's localStorage
  until the asset version changes. After editing a page stylesheet in a dev container, touch
  `sites/assets/assets.json`, or your browser keeps the old rules while a fresh playwright context shows the new ones.

- **A fired dish stays on the bill**: the bin in the editor row takes a line off only while it is unsent. Upstream let
  a waiter void a line at "Sent", and `kot_rounds_js.py` widened that to every later status so that rounds would not
  take it away. Nobody at Etham could use it, because the editor row was never drawn on a table with a space in its
  name. Fixing the row would have handed every waiter a silent void, with no PIN, no reason and only frappe's version
  history as a trace. `sent_line_stays.py` ties the bin to the statuses a line can still be edited in, and
  `TableOrder.delete_item` refuses the same removal from a direct call. Dividing a check passes `unrestricted` and can
  still move a fired dish. The cashier's Release is how a check the kitchen already has gets voided. The row's
  Discount and Rate boxes work only when the POS Profile allows them, and Etham's has both switched off.

- **The payment notice**: a banner along the bottom of every desk page. The picture,
  `restaurant/patches/images/payment-notice.webp`, was cut from the owner's mockup: a lit tree with gifts, a string of
  lights, snow and two pines. The mockup's countdown pill was painted out of it. It shows while the global default
  `rm_payment_due` holds a time with its offset, such as `2026-12-20T00:00:00+03:00`. Set or clear it with
  `frappe.db.set_default` in the console, then `bench clear-cache`. A tab that is already open keeps the old state
  until it is reloaded. The countdown to that time is commented out in `payment_notice.js` while the client has a
  grace period. Uncomment it and rebake to show it again; it reads "Payment overdue" once the time passes. The banner
  scales with the screen width (its band is 106 of the picture's 2964 pixels), which is why the countdown is placed
  in `vw`. On the till it sits on the 25px footer, and it lifts the floor and shortens every `.modal` by its own
  height. `notice_probe.mjs` checks the layout, checks the countdown only when it is on, and skips while the notice
  is off.
  The same default switches the *Etham payment reminder*, a Notification made on live on 19 Dec 2026 and not in this
  repo. It is a separate email sent at each close, after the daily report and to the same recipient, and its condition
  is `frappe.db.get_default("rm_payment_due")`. Clearing the default takes down the banner and stops the email.
  Notifications render inside the closing's submit, so a template error there stops the day from closing.
- **The till's top edge**: the floor is a fixed layer at z-index 200, pinned by upstream 60px down. The v16 page head
  is 48px plus a border, so a blank strip sat above the room tabs, and the head's "⋯" menu opened under the floor,
  where a tap on "Release a table" hit a room tab. `seats.css` starts the floor at the head's bottom and lifts the
  head above it on the till.

## Working on it

- Run seed functions via console (NOT `bench execute` — the module doesn't resolve there, and piped multi-line IPython mangles indentation):
  `echo 'exec(open("apps/restaurant_management/restaurant_management/demo_seed.py").read(), globals()); seed()' | docker compose exec -T backend bench --site <site> console`
  The script lives in the container only after `deploy.sh` copies it — re-copy after container recreation.
- **A shift opened on an earlier date puts "Yesterday's shift is still open" over every page**, and its
  backdrop swallows every tap — suites fail with "+ does nothing" and no error. `run-all.sh` banks a
  stale local shift first (`e2e/day_prep.py`); never point that at a live site.
- The floor layout is data: each `Restaurant Object` carries `data_style` JSON (x/y/z/width/height). `layout_floor()` re-grids everything; origin starts at x=60 — the desk sidebar no longer overlaps the page (see below).
- Full-POS look: `restaurant-manage` passes `hide_sidebar: true` to `make_app_page` (v16 built-in; the container auto-restores the sidebar on route change). The footer "Close" link navigates back to `/app`; the accounting shift-close (POS Closing Entry) stays in the page menu, Shift+Ctrl+C.
- Paying a check frees **that party's** seats, not the table:
  `free_table(table, booking=...)`. `TableOrder.make_invoice` passes its own
  booking — without it, paying one check evicts the strangers next to them.
- Inventory model: dishes are non-stock; 20 stocked ingredients + a BOM per dish; `backflush()` posts one Material Issue covering all un-flushed POS Invoices (tracked via a `RESTAURANT-BACKFLUSH:` tag in Stock Entry remarks). Run at day end or via cron.
- DB access: `docker compose exec -T backend bench --site <site> mariadb < file.sql`. MariaDB root password defaults to `123` (compose default) unless `DB_PASSWORD` is set.

## Redeploying

`restaurant/redeploy.sh` — pull, rebake, roll, migrate, clear caches. Nobody is
logged out: sessions live in the database, and `clear-cache` only drops
redis-held page scripts, styles and boot info.

Browser caching bites hard, and the origin lies to you. Frappe appends
`?v=<version>` to each asset it fetches, where the version is
`os.path.getmtime(sites/assets/assets.json)`. Patching JS in place never
touches that file, so the URL is unchanged — and Cloudflare fronts this site
caching `/assets` for `max-age=14400`, keyed on the full URL. The edge
therefore serves the **pre-patch** body for four hours while `curl` against
127.0.0.1:8080 shows the patch present. Diagnose with
`cf-cache-status` and always fix it by bumping the version:

    docker compose exec -T backend touch sites/assets/assets.json

frappe re-imports a standard workspace only when the JSON's `modified` is **newer than the
stored row**, so a patch that adds a shortcut must stamp the JSON with the bake time — a fixed
date left *M-Pesa Payments* (and four other shortcuts) missing on live until a forced import.

`redeploy.sh` does this. The `app_include_js`/`app_include_css` helpers are a
second trap: frappe emits them as **bare** `/assets` URLs, so the edge served the
pre-deploy `drag.js` and form classes for hours after every deploy —
`versioned_includes.py` stamps them with the bake id in `hooks.py`, and
`redeploy.sh` purges Cloudflare when `CF_ZONE_ID`/`CF_API_TOKEN` are in `.env`.
Open tabs are the third: frappe reloads a tab only for its own version bump, so a floor
opened before a redeploy runs the old patch layer until reloaded — `RM_seats.watch_build()`
polls `house.asset_version()` and reloads at a quiet moment.
**Never append your own query string to a `frappe.require` asset
path** instead: `assets.extn()` reads the extension from *after* the `?`, so
`x.js?v=1` resolves to no handler and the whole floor fails to load. Each bake
stamps `window.RM_BUILD` purely so you can tell which build a browser has.

`node --check` is not enough for these appends. It validates syntax, and the
failure mode here is runtime: the page file ends in a class expression with no
terminator, so an appended `(` reads as a call. Blocks are separated with `;`,
and the only real check is loading the page in a browser.

## Live deployment

One production instance runs at frappe.ikobriq.com (site named exactly that) on a VPS shared with other services; Caddy fronts it → 127.0.0.1:8080. Its server-side clone of this repo tracks `origin/main`. Credentials are not in this repo — ask the owner.
