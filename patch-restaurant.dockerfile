FROM custom-erpnext:v16.32.3
USER frappe
# Refuse to build on an app version we have not reviewed. Our patches anchor on
# exact upstream source, and the restaurant app tracks a tagless master.
COPY restaurant/PINNED_APPS /tmp/PINNED_APPS
COPY restaurant/patches/assert_pins.py /tmp/assert_pins.py
RUN python3 /tmp/assert_pins.py

RUN sed -i "s/Sales Taxes And Charges/Sales Taxes and Charges/; s/tax += item.tax_amount$/tax += (item.tax_amount or 0)/; s/amount += item.amount$/amount += (item.amount or 0)/; s/\"rate\", \"amount\"/\"rate\", \"tax_amount\"/; s/tax\.amount or 0/tax.tax_amount or 0/" apps/restaurant_management/restaurant_management/restaurant_management/doctype/table_order/table_order.py
RUN sed -i "s/ RM = new RestaurantManage(wrapper);/ RM = window.RM = new RestaurantManage(wrapper);/" apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js
RUN sed -i 's/single_column: true$/single_column: true,\n    hide_sidebar: true/' apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js \
 ; sed -i 's|self.close_pos();|window.location.href = "/app";|g' apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js \
 && node --check apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js
# v16 page-closure trap (same as window.RM): the class asset files read these constants globally
RUN grep -q 'Object.assign(window, { TRANSFER' apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js \
 || sed -i 's/^const \[TRANSFER/Object.assign(window, { TRANSFER: "Transfer", UPDATE: "Update", DELETE: "Delete", INVOICED: "Invoiced", ADD: "Add", QUEUE: "queue", SPLIT: "Split", DOUBLE_CLICK_DELAY: "double_click" });\nconst [TRANSFER/' apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js \
 && node --check apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js
# make_reservation() fires before template() creates reservation_wrapper — guard it (TypeError: reading 'JQ')
RUN grep -q 'this.reservation_wrapper && Reservation.render' apps/restaurant_management/restaurant_management/public/restaurant/js/order-manage-class.js \
 || sed -i 's|Reservation.render(this.table.data.name, this.reservation_wrapper.JQ());|this.reservation_wrapper \&\& Reservation.render(this.table.data.name, this.reservation_wrapper.JQ());|' apps/restaurant_management/restaurant_management/public/restaurant/js/order-manage-class.js \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/order-manage-class.js
# order header: unguarded ${this.table.data.customer} renders "null" when no customer is checked in
RUN sed -i 's|${this.table.data.description}) ${this.table.data.customer}`|${this.table.data.description}) ${this.table.data.customer \|\| ""}`|' apps/restaurant_management/restaurant_management/public/restaurant/js/order-manage-class.js \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/order-manage-class.js
# v16 renamed get_item_details' kwarg args->ctx — without this every add-to-cart 500s and the cart stays empty
RUN grep -q 'args: { ctx: item }' apps/restaurant_management/restaurant_management/public/restaurant/js/product-item-class.js \
 || sed -i 's|args: { args: item }|args: { ctx: item }|' apps/restaurant_management/restaurant_management/public/restaurant/js/product-item-class.js \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/product-item-class.js
# food cards: item.description is often null — don't render the literal "null"
RUN sed -i 's/\${description}/\${description || ""}/' apps/restaurant_management/restaurant_management/public/restaurant/js/menu-manage-class.js apps/restaurant_management/restaurant_management/public/restaurant/js/product-item-class.js \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/menu-manage-class.js \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/product-item-class.js
# food cards inherit frappe's desk-shortcut hover (dark border) — neutralize it
COPY restaurant/patches/restaurant_manage_css_append.css /tmp/rm_css_append.css
RUN grep -q 'rm-no-card-hover' apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.css \
 || cat /tmp/rm_css_append.css >> apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.css
# restaurant-kit features: guest order tracker + in-POS menu item editor (writes stay on frappe doctypes)
COPY restaurant/patches/api_append.py /tmp/api_append.py
RUN grep -q 'def upsert_menu_item' apps/restaurant_management/restaurant_management/api.py \
 || cat /tmp/api_append.py >> apps/restaurant_management/restaurant_management/api.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/api.py').read())"
# a manager holds Item Manager, not Sales Master Manager — pricing must not demand it
COPY restaurant/patches/menu_price_perm.py /tmp/menu_price_perm.py
RUN python3 /tmp/menu_price_perm.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/api.py').read())"
COPY restaurant/patches/order-status.html apps/restaurant_management/restaurant_management/public/order-status.html
COPY restaurant/patches/menu-item-editor.js apps/restaurant_management/restaurant_management/public/restaurant/js/menu-item-editor.js
RUN grep -q 'menu-item-editor.js' apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js \
 || sed -i "s|'js/items-tree-class.js',|'js/items-tree-class.js',\n      'js/menu-item-editor.js',|" apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js \
 && node --check apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/menu-item-editor.js
COPY restaurant/patches/restaurant_booking_append.py /tmp/rb_append.py
RUN sed -i '/^\tdef before_insert/,/self.customer = customer.name$/d' apps/restaurant_management/restaurant_management/restaurant_management/doctype/restaurant_booking/restaurant_booking.py \
 ; grep -q "_ensure_walkin_customer" apps/restaurant_management/restaurant_management/restaurant_management/doctype/restaurant_booking/restaurant_booking.py \
 || cat /tmp/rb_append.py >> apps/restaurant_management/restaurant_management/restaurant_management/doctype/restaurant_booking/restaurant_booking.py \
 ; sed -i '/set_value("Customer", self.name, "mobile_no"/s/self.name/self.customer/' apps/restaurant_management/restaurant_management/restaurant_management/doctype/restaurant_booking/restaurant_booking.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/restaurant_booking/restaurant_booking.py').read())"
RUN python3 - <<'PY'
# Undo the asset-url stamping baked into earlier images: it broke frappe's loader.
path = "apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js"
src = open(path).read()
bad = '${asset}?v=${window.RM_BUILD || "0"}'
if bad in src:
    open(path, "w").write(src.replace(bad, "${asset}"))
    print("reverted asset url stamping")
PY

# Our appended blocks are stripped before being re-appended: a grep guard would
# skip the append after we edit a block, silently serving the old version forever.
RUN python3 - <<'PY'
for path, markers in (
    ("apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js",
     ("\n// One house shift: erpnext bills",)),
    ("apps/restaurant_management/restaurant_management/restaurant_management/doctype/table_order/table_order.py",
     ("\n    def _party(", "\n    def _stamp_waiter(")),
    ("apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.css",
     ("\n/* rm-waiter-badge",)),
):
    body = open(path).read()
    cuts = [c for c in (body.find(m) for m in markers) if c != -1]
    if cuts:
        open(path, "w").write(body[:min(cuts)].rstrip() + "\n")
        print("reset " + path)
PY

# one house shift: erpnext bills against the newest open POS Opening Entry per profile,
# so the stock per-user lookup stranded every waiter who did not open the shift
COPY --chown=frappe:frappe restaurant/patches/house.py apps/restaurant_management/restaurant_management/house.py
COPY --chown=frappe:frappe restaurant/patches/shipped apps/restaurant_management/restaurant_management/rm_shipped
COPY restaurant/patches/house_shift_override.js /tmp/house_shift_override.js
RUN { echo ';'; cat /tmp/house_shift_override.js; } >> apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js && node --check apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/house.py').read())"

RUN grep -q 'RM_house_shift(this.pos' apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js \
 || sed -i 's|window.cur_pos = this.pos;|window.cur_pos = this.pos;\n          this.pos.check_opening_entry = (p) => RM_house_shift(this.pos, p);|' apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js \
 && node --check apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js

# host stand: seat a walk-in by name onto a table that fits, then straight to the pad
COPY restaurant/patches/host_stand.js /tmp/host_stand.js
RUN { echo ';'; cat /tmp/host_stand.js; } >> apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js && node --check apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js
RUN grep -q 'RM_host_stand.mount(this)' apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js \
 || sed -i "s|() => this.page.set_title(__('Restaurant Manage')),|() => { this.page.set_title(__('Restaurant Manage')); window.RM_host_stand \&\& RM_host_stand.mount(this); },|" apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js \
 && node --check apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js

# waiter attribution: a Restaurant Waiter record with a PIN, stamped down the chain
COPY --chown=frappe:frappe restaurant/patches/doctype/restaurant_waiter apps/restaurant_management/restaurant_management/restaurant_management/doctype/restaurant_waiter
COPY restaurant/patches/table_order_waiter.py /tmp/table_order_waiter.py
RUN grep -q 'to_doc.waiter' apps/restaurant_management/restaurant_management/restaurant_management/doctype/table_order/table_order.py \
 || sed -i 's|        to_doc.table = self.table|        to_doc.table = self.table\n        to_doc.waiter = self.get("waiter")|' apps/restaurant_management/restaurant_management/restaurant_management/doctype/table_order/table_order.py
# The invoice has to name the party too, or a shared table bills to one guest.
RUN grep -q 'to_doc.booking' apps/restaurant_management/restaurant_management/restaurant_management/doctype/table_order/table_order.py \
 || sed -i 's|        to_doc.waiter = self.get("waiter")|        to_doc.waiter = self.get("waiter")\n        to_doc.booking = self.get("booking")|' apps/restaurant_management/restaurant_management/restaurant_management/doctype/table_order/table_order.py
RUN cat /tmp/table_order_waiter.py >> apps/restaurant_management/restaurant_management/restaurant_management/doctype/table_order/table_order.py && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/table_order/table_order.py').read())"

# the floor needs to know who holds each table, and say so on the tile
RUN grep -q 'customer,waiter' apps/restaurant_management/restaurant_management/restaurant_management/doctype/restaurant_object/restaurant_object.py \
 || sed -i 's|,restricted_to_branches,customer"|,restricted_to_branches,customer,waiter"|' apps/restaurant_management/restaurant_management/restaurant_management/doctype/restaurant_object/restaurant_object.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/restaurant_object/restaurant_object.py').read())"
RUN grep -q 'RM_waiter_badge(this.data.waiter)' apps/restaurant_management/restaurant_management/public/restaurant/js/restaurant-object-class.js \
 || sed -i 's|            \${this.description.html()}|            \${this.description.html()}\n            \${window.RM_waiter_badge ? RM_waiter_badge(this.data.waiter) : ""}|' apps/restaurant_management/restaurant_management/public/restaurant/js/restaurant-object-class.js \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/restaurant-object-class.js
COPY restaurant/patches/door.js /tmp/door.js
COPY restaurant/patches/waiter_pad.js /tmp/waiter_pad.js
RUN { echo ';'; cat /tmp/door.js; } >> apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js && node --check apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js
RUN { echo ';'; cat /tmp/waiter_pad.js; } >> apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js && node --check apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js
RUN grep -q 'RM_waiter.mount(this)' apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js \
 || sed -i 's|RM_host_stand.mount(this);|RM_host_stand.mount(this); window.RM_waiter \&\& RM_waiter.mount(this); window.RM_door \&\& RM_door.mount(this);|' apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js \
 && node --check apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js
# a deleted waiter left dead links that stopped the day from ever banking
COPY restaurant/patches/waiter_not_deletable.py /tmp/waiter_not_deletable.py
RUN python3 /tmp/waiter_not_deletable.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/restaurant_waiter/restaurant_waiter.py').read())"
# seating into a room this user cannot see threw and froze the floor
COPY restaurant/patches/navigate_guard.py /tmp/navigate_guard.py
RUN python3 /tmp/navigate_guard.py \
 && node --check apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js
# a typed Description was silently reverted: the description names the record
COPY restaurant/patches/rename_on_description.py /tmp/rename_on_description.py
RUN python3 /tmp/rename_on_description.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/restaurant_object/restaurant_object.py').read())"
COPY restaurant/patches/rename_refresh.py /tmp/rename_refresh.py
RUN python3 /tmp/rename_refresh.py \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/restaurant-object-class.js
# saving Update Table before its values loaded wiped the seat count to 0
COPY restaurant/patches/desk_form_partial_save.py /tmp/desk_form_partial_save.py
RUN python3 /tmp/desk_form_partial_save.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/desk_form/desk_form.py').read())"
# the dialog blanked numeric fields on open (frappe applies an empty default to numbers)
COPY restaurant/patches/form_keeps_record_values.py /tmp/form_keeps_record_values.py
RUN python3 /tmp/form_keeps_record_values.py \
 && node --check apps/restaurant_management/restaurant_management/public/helper/js/frappe-form-class.js
# a resize overlapping another save vanished; the broadcast carried the old style
COPY restaurant/patches/tile_save_reliable.py /tmp/tile_save_reliable.py
RUN python3 /tmp/tile_save_reliable.py \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/restaurant-object-class.js \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/restaurant_object/restaurant_object.py').read())"
# a drag on an unselected tile did nothing until a second drag
COPY restaurant/patches/drag_selects.py /tmp/drag_selects.py
RUN python3 /tmp/drag_selects.py \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/restaurant-object-class.js
# a station without Restaurant Manager was shown a floor with no rooms at all
COPY restaurant/patches/floor_visibility.py /tmp/floor_visibility.py
RUN python3 /tmp/floor_visibility.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/restaurant_settings/restaurant_settings.py').read())"
COPY restaurant/patches/seats.js /tmp/seats.js
RUN { echo ';'; cat /tmp/seats.js; } >> apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js && node --check apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js
RUN grep -q 'RM_seats.mount(this)' apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js \
 || sed -i 's|window.RM_door \&\& RM_door.mount(this);|window.RM_door \&\& RM_door.mount(this); window.RM_seats \&\& RM_seats.mount(this);|' apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js \
 && node --check apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js

COPY restaurant/patches/seats.css /tmp/seats.css
COPY restaurant/patches/waiter_badge.css /tmp/waiter_badge.css
COPY restaurant/patches/responsive.css /tmp/responsive.css
COPY restaurant/patches/menu_card.css /tmp/menu_card.css
COPY restaurant/patches/floor_handles.css /tmp/floor_handles.css
COPY restaurant/patches/door.css /tmp/door.css
COPY restaurant/patches/cart.css /tmp/cart.css
RUN cat /tmp/waiter_badge.css /tmp/seats.css /tmp/responsive.css /tmp/menu_card.css /tmp/door.css /tmp/floor_handles.css /tmp/cart.css >> apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.css
COPY --chown=frappe:frappe restaurant/patches/report/sales_by_waiter apps/restaurant_management/restaurant_management/restaurant_management/report/sales_by_waiter
# one waiter's day, line by line, reached by clicking their name on Sales by Waiter
COPY --chown=frappe:frappe restaurant/patches/report/waiter_day_book apps/restaurant_management/restaurant_management/restaurant_management/report/waiter_day_book

# Build id, for telling at a glance which bake a browser is running. Do NOT append
# it to asset URLs: frappe's assets.extn() reads the extension from after the "?",
# so x.js?v=1 has no handler and the floor never loads. frappe.require already
# appends its own version to every asset it fetches.
COPY restaurant/patches/build_stamp.js /tmp/build_stamp.js
RUN { echo ';'; cat /tmp/build_stamp.js; } >> apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js \
 && sed -i "s|__RM_BUILD__|$(date -u +%Y%m%d%H%M%S)|" apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js \
 && node --check apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js
# a banner along the bottom of every desk page, shown while the rm_payment_due default holds a time
COPY --chown=frappe:frappe restaurant/patches/images apps/restaurant_management/restaurant_management/public/images
COPY --chown=frappe:frappe restaurant/patches/payment_notice.js apps/restaurant_management/restaurant_management/public/notice/payment-notice.js
COPY --chown=frappe:frappe restaurant/patches/payment_notice.css apps/restaurant_management/restaurant_management/public/notice/payment-notice.css
COPY restaurant/patches/_patchlib.py /tmp/_patchlib.py
COPY restaurant/patches/payment_notice_hook.py /tmp/payment_notice_hook.py
RUN python3 /tmp/payment_notice_hook.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/hooks.py').read())" \
 && node --check apps/restaurant_management/restaurant_management/public/notice/payment-notice.js
# a maintenance screen over the whole desk, shown while the rm_pos_suspended default is set
COPY --chown=frappe:frappe restaurant/patches/pos_suspend.js apps/restaurant_management/restaurant_management/public/suspend/pos-suspend.js
COPY --chown=frappe:frappe restaurant/patches/pos_suspend.css apps/restaurant_management/restaurant_management/public/suspend/pos-suspend.css
COPY restaurant/patches/pos_suspend_hook.py /tmp/pos_suspend_hook.py
RUN python3 /tmp/pos_suspend_hook.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/hooks.py').read())" \
 && node --check apps/restaurant_management/restaurant_management/public/suspend/pos-suspend.js
# the app's bare app_include_js/css URLs were cached by the CDN across deploys
COPY restaurant/patches/versioned_includes.py /tmp/versioned_includes.py
RUN python3 /tmp/versioned_includes.py "$(date -u +%Y%m%d%H%M%S)" \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/hooks.py').read())"

# tapping a dish with no open check was a silent no-op; make it open the check
COPY restaurant/patches/autostart_order.py /tmp/autostart_order.py
RUN python3 /tmp/autostart_order.py && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/product-item-class.js

# a real-sized menu 400'd the items panel: the group list was one entry per dish
COPY restaurant/patches/dedupe_item_groups.py /tmp/dedupe_item_groups.py
RUN python3 /tmp/dedupe_item_groups.py && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/restaurant_settings/restaurant_settings.py').read())"

# deleting a table silently failed: _delete was a @property, so dispatch called None
COPY restaurant/patches/fix_table_delete.py /tmp/fix_table_delete.py
RUN python3 /tmp/fix_table_delete.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/restaurant_object/restaurant_object.py').read())" \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/restaurant-object-class.js

# Deleting from the floor: frappe refuses while ANY row links a record, cancelled
# checks and released seatings included. The table trash said "deletable" over a
# voided check and then threw the raw link error; the room's delete never ran at
# all. Both now name what goes, or say plainly what keeps it.
COPY restaurant/patches/_patchlib.py /tmp/_patchlib.py
COPY restaurant/patches/table_delete.py /tmp/table_delete.py
RUN python3 /tmp/table_delete.py && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/restaurant-object-class.js
COPY restaurant/patches/room_delete.py /tmp/room_delete.py
RUN python3 /tmp/room_delete.py \
 && node --check apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/restaurant-room-class.js

# the pay form read this.actions before make() created it, so checkout threw
COPY restaurant/patches/fix_pay_form_init.py /tmp/fix_pay_form_init.py
RUN python3 /tmp/fix_pay_form_init.py && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/pay-form-class.js

# covers was mandatory on the pay form and blocked payment; default it instead
COPY restaurant/patches/dinners_not_mandatory.py /tmp/dinners_not_mandatory.py
RUN python3 /tmp/dinners_not_mandatory.py && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/pay-form-class.js

# Table turns: how many parties a table served and how long each sat
COPY --chown=frappe:frappe restaurant/patches/report/table_turns apps/restaurant_management/restaurant_management/restaurant_management/report/table_turns

# paying the check closes the booking, which frees the table and stamps the turn
COPY restaurant/patches/free_table_on_payment.py /tmp/free_table_on_payment.py
RUN python3 /tmp/free_table_on_payment.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/table_order/table_order.py').read())"

# the reports and the waiter list had no way in but search
COPY restaurant/patches/workspace_reports.py /tmp/workspace_reports.py
RUN python3 /tmp/workspace_reports.py \
 && python3 -c "import json; json.load(open('apps/restaurant_management/restaurant_management/restaurant_management/workspace/restaurant/restaurant.json'))"

# Stock the kitchen actually burns: sale -> recipe -> issue, plus waste and variance
COPY --chown=frappe:frappe restaurant/patches/inventory.py apps/restaurant_management/restaurant_management/inventory.py
COPY --chown=frappe:frappe restaurant/patches/report/restock_list apps/restaurant_management/restaurant_management/restaurant_management/report/restock_list
COPY --chown=frappe:frappe restaurant/patches/report/consumption_variance apps/restaurant_management/restaurant_management/restaurant_management/report/consumption_variance
COPY --chown=frappe:frappe restaurant/patches/report/m_pesa_payments apps/restaurant_management/restaurant_management/restaurant_management/report/m_pesa_payments
# the folder frappe derives from the name: scrub("M-Pesa Payments") is m_pesa_payments; an earlier bake used mpesa_payments
RUN rm -rf apps/restaurant_management/restaurant_management/restaurant_management/report/mpesa_payments
RUN python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/inventory.py').read())"

# stock the kitchen actually burns: sale -> recipe -> issue, plus waste and variance
COPY --chown=frappe:frappe restaurant/patches/inventory.py apps/restaurant_management/restaurant_management/inventory.py
RUN python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/inventory.py').read())"
COPY --chown=frappe:frappe restaurant/patches/report/restock_list apps/restaurant_management/restaurant_management/restaurant_management/report/restock_list
COPY --chown=frappe:frappe restaurant/patches/report/consumption_variance apps/restaurant_management/restaurant_management/restaurant_management/report/consumption_variance

# a table named "Table 1" breaks every jQuery id selector built from its name
COPY restaurant/patches/id_selector_spaces.py /tmp/id_selector_spaces.py
RUN python3 /tmp/id_selector_spaces.py \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/order-manage-class.js \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/menu-manage-class.js \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/process-manage-class.js

# the receipt modal embedded a PDF that never laid out, so it opened blank
COPY restaurant/patches/print_receipt.py /tmp/print_receipt.py
RUN python3 /tmp/print_receipt.py && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/pay-form-class.js
# card initials abbreviated "Cappuccino (Double)" to a bracket
COPY restaurant/patches/card_initials.py /tmp/card_initials.py
RUN python3 /tmp/card_initials.py \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/product-item-class.js
# photo-first card with a - n + pill; runs after card_initials, which it anchors on
COPY restaurant/patches/card_layout.py /tmp/card_layout.py
RUN python3 /tmp/card_layout.py \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/product-item-class.js
# 160 of 170 dishes rendered, the rest behind a blank spacer; one limit governs render and fetch
COPY restaurant/patches/all_cards.py /tmp/all_cards.py
RUN python3 /tmp/all_cards.py \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/product-item-class.js

# the floor remembered an empty room and looked broken
COPY restaurant/patches/skip_empty_room.py /tmp/skip_empty_room.py
RUN python3 /tmp/skip_empty_room.py \
 && node --check apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js

# the kitchen board never said which waiter to hand the plate to
COPY restaurant/patches/kitchen_ticket_waiter.py /tmp/kitchen_ticket_waiter.py
RUN python3 /tmp/kitchen_ticket_waiter.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/restaurant_object/restaurant_object.py').read())" \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/process-manage-class.js
# deliveries: the fee rides on the bill, the address rides on both ticket payloads
COPY restaurant/patches/delivery_ticket.py /tmp/delivery_ticket.py
RUN python3 /tmp/delivery_ticket.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/table_order/table_order.py').read()); ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/restaurant_object/restaurant_object.py').read())" \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/table-order-class.js \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/pay-form-class.js

# M-Pesa: the payment row carries the customer's confirmation code, verified and unused
COPY restaurant/patches/mpesa_reference.py /tmp/mpesa_reference.py
RUN python3 /tmp/mpesa_reference.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/table_order/table_order.py').read())"

# a closed counter still accepted new checks through the pad's + button
COPY restaurant/patches/gate_orders_when_closed.py /tmp/gate_orders_when_closed.py
RUN python3 /tmp/gate_orders_when_closed.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/restaurant_object/restaurant_object.py').read())"

# a pad opened on a shared table selected nothing, so Complete refused
COPY restaurant/patches/pad_pick_on_open.py /tmp/pad_pick_on_open.py
RUN python3 /tmp/pad_pick_on_open.py \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/order-manage-class.js
# the Order button trusted a stale server count and sat disabled on a fresh pad
COPY restaurant/patches/order_counts_locally.py /tmp/order_counts_locally.py
RUN python3 /tmp/order_counts_locally.py \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/table-order-class.js \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/order-manage-class.js
# money documents are voided by cancelling, never deleted; the series never rewinds
COPY restaurant/patches/no_deleting_money.py /tmp/no_deleting_money.py
RUN python3 /tmp/no_deleting_money.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/hooks.py').read())" \
 && python3 -c "import ast; ast.parse(open('apps/frappe/frappe/model/naming.py').read())"

# what the restaurant owns, counted rather than costed: erpnext's Asset refuses a
# record with no purchase amount, which is the back-and-forth this replaces
COPY --chown=frappe:frappe restaurant/patches/doctype/restaurant_asset_category apps/restaurant_management/restaurant_management/restaurant_management/doctype/restaurant_asset_category
COPY --chown=frappe:frappe restaurant/patches/doctype/restaurant_asset apps/restaurant_management/restaurant_management/restaurant_management/doctype/restaurant_asset
RUN python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/restaurant_asset/restaurant_asset.py').read())" \
 && node --check apps/restaurant_management/restaurant_management/restaurant_management/doctype/restaurant_asset/restaurant_asset_list.js

# tapping an empty table seats a party first: PIN, waiter, covers, then the check
COPY restaurant/patches/tile_seats.py /tmp/tile_seats.py
RUN python3 /tmp/tile_seats.py \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/restaurant-object-class.js

# a bill's payment method belongs on the invoice, not buried in a child table
COPY restaurant/patches/payment_modes_field.py /tmp/payment_modes_field.py
RUN python3 /tmp/payment_modes_field.py

# a waiter sign-in is not refused for a geofence that was never assigned
COPY restaurant/patches/checkin_geofence_order.py /tmp/checkin_geofence_order.py
RUN python3 /tmp/checkin_geofence_order.py \
 && python3 -c "import ast; ast.parse(open('apps/hrms/hrms/hr/doctype/employee_checkin/employee_checkin.py').read())"

# a dish joining the menu is sold as a recipe, never from stock
COPY restaurant/patches/menu_hook.py /tmp/menu_hook.py
RUN python3 /tmp/menu_hook.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/hooks.py').read())"

# firing an order names the waiter holding the tablet, per line
COPY restaurant/patches/dispatch_identity.py /tmp/dispatch_identity.py
RUN python3 /tmp/dispatch_identity.py \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/table-order-class.js

# the pad's + and a dish with no check go through Seat guest, not round it
COPY restaurant/patches/pad_plus_seats.py /tmp/pad_plus_seats.py
RUN python3 /tmp/pad_plus_seats.py \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/order-manage-class.js \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/product-item-class.js

# a @property reached through api.call fired on getattr, then got called
COPY restaurant/patches/api_property_call.py /tmp/api_property_call.py
RUN python3 /tmp/api_property_call.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/api.py').read())"

# a database deadlock surfaced to the floor and left the item queued
COPY restaurant/patches/retry_deadlock.py /tmp/retry_deadlock.py
RUN python3 /tmp/retry_deadlock.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/api.py').read())"

# splitting a check crashed on the customization fields divide() never sent
COPY restaurant/patches/fix_divide_split.py /tmp/fix_divide_split.py
RUN python3 /tmp/fix_divide_split.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/table_order/table_order.py').read())"

# the kitchen ticket and the table bill used the same blank modal
COPY restaurant/patches/print_ticket.py /tmp/print_ticket.py
RUN python3 /tmp/print_ticket.py \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/pay-form-class.js \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/process-manage-class.js \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/table-order-class.js

# the pay form asks for the M-Pesa code beside the amount and refuses to pay without it
COPY restaurant/patches/mpesa_code.py /tmp/mpesa_code.py
RUN python3 /tmp/mpesa_code.py \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/pay-form-class.js

# the order pad's menu opens before its DOM lands and renders nothing
COPY restaurant/patches/items_tree_race.py /tmp/items_tree_race.py
RUN python3 /tmp/items_tree_race.py && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/items-tree-class.js

# rooms and tables carry their readable description as their name, not a hash
COPY restaurant/patches/clean_names.py /tmp/clean_names.py
RUN python3 /tmp/clean_names.py
COPY --chown=frappe:frappe restaurant/rename_objects.py apps/restaurant_management/restaurant_management/rename_objects.py
RUN python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/rename_objects.py').read())"

# closing the selling day from the floor
COPY restaurant/patches/close_day.js /tmp/close_day.js
RUN { echo ';'; cat /tmp/close_day.js; } >> apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js \
 && node --check apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js
RUN grep -q 'RM_close_day.mount(this)' apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js \
 || sed -i 's|window.RM_door \&\& RM_door.mount(this);|window.RM_door \&\& RM_door.mount(this); window.RM_close_day \&\& RM_close_day.mount(this);|' apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js \
 && node --check apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js

# the public QR menu (etham.cli.ke) pulls the live menu through this endpoint
COPY restaurant/patches/etham_api.py apps/restaurant_management/restaurant_management/etham_api.py
RUN python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/etham_api.py').read())"

# the Order (fire-to-kitchen) button greyed out for freshly-added lines
COPY restaurant/patches/order_button_pending.py /tmp/order_button_pending.py
RUN python3 /tmp/order_button_pending.py \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/table-order-class.js

# a fired check stayed Attending, so the kitchen board filtered it out
COPY restaurant/patches/order_status_sent.py /tmp/order_status_sent.py
RUN python3 /tmp/order_status_sent.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/table_order/table_order.py').read())"

# the kitchen/bar board rendered no tickets in grouped mode
COPY restaurant/patches/kitchen_board_group.py /tmp/kitchen_board_group.py
RUN python3 /tmp/kitchen_board_group.py \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/process-manage-class.js

# the table bill / kitchen ticket wasted ~145mm of 80mm roll per slip
COPY restaurant/patches/order_account_80mm.html /tmp/order_account_80mm.html
COPY restaurant/patches/order_account_80mm.py /tmp/order_account_80mm.py
RUN python3 /tmp/order_account_80mm.py \
 && python3 -c "import json; json.load(open('apps/restaurant_management/restaurant_management/restaurant_management/print_format/order_account/order_account.json'))"

# point the real bill/ticket format (Etham Order Bill) at the 80mm template
COPY restaurant/patches/bill_format_80mm.py /tmp/bill_format_80mm.py
RUN python3 /tmp/bill_format_80mm.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/house.py').read())"
# wire the price-free kitchen copy (kitchen=1) on board prints
COPY restaurant/patches/kitchen_copy.py /tmp/kitchen_copy.py
RUN python3 /tmp/kitchen_copy.py \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/pay-form-class.js \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/process-manage-class.js

# the receipt threw on every render (posting_time is a timedelta, not sliceable)
COPY restaurant/patches/receipt_time_fix.py /tmp/receipt_time_fix.py
RUN python3 /tmp/receipt_time_fix.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/house.py').read())"

# seating a walk-in demanded a typed name every time (and minted a Customer per typo)
COPY restaurant/patches/walkin_default.py /tmp/walkin_default.py
RUN python3 /tmp/walkin_default.py \
 && node --check apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/house.py').read())"

# a bill that failed to print was unreachable once the check was invoiced
COPY restaurant/patches/reprint.js /tmp/reprint.js
COPY restaurant/patches/reprint_bill.py /tmp/reprint_bill.py
RUN python3 /tmp/reprint_bill.py \
 && node --check apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/house.py').read())"

# Reprint button on the POS Invoice list rows
COPY restaurant/patches/pos_invoice_list.js /tmp/pos_invoice_list.js
COPY restaurant/patches/reprint_list.py /tmp/reprint_list.py
RUN python3 /tmp/reprint_list.py \
 && node --check apps/restaurant_management/restaurant_management/public/js/pos_invoice_list.js \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/hooks.py').read())"

# a kitchen ticket per FIRED ROUND. Adding to an open check used to drag the
# ticket the chef was already cooking back to "Sent"; progress now lives on the
# dishes, and each trip to the kitchen is its own card. The three steps below
# ship together or the board half-applies — the manifest enforces that.
COPY restaurant/patches/kot_rounds_order.py /tmp/kot_rounds_order.py
RUN python3 /tmp/kot_rounds_order.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/table_order/table_order.py').read())"

COPY restaurant/patches/kot_rounds_board.py /tmp/kot_rounds_board.py
RUN python3 /tmp/kot_rounds_board.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/restaurant_object/restaurant_object.py').read())"

COPY restaurant/patches/kot_rounds_js.py /tmp/kot_rounds_js.py
RUN python3 /tmp/kot_rounds_js.py \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/process-manage-class.js \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/pay-form-class.js

# deleting a check erased food the kitchen had already cooked: _delete emptied
# the child table before either guard could look at it
COPY restaurant/patches/order_delete_guard.py /tmp/order_delete_guard.py
RUN python3 /tmp/order_delete_guard.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/table_order/table_order.py').read())"

# the kitchen board's pill for a fired ticket read "Whiting"
COPY restaurant/patches/status_label_fix.py /tmp/status_label_fix.py
RUN python3 /tmp/status_label_fix.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/setup/install.py').read())"

# splitting a check truncated fractional quantities off the bill
COPY restaurant/patches/divide_qty_fix.py /tmp/divide_qty_fix.py
RUN python3 /tmp/divide_qty_fix.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/table_order/table_order.py').read())"

# bills were being paid for food the kitchen was never told about
COPY restaurant/patches/unsent_at_payment.py /tmp/unsent_at_payment.py
RUN python3 /tmp/unsent_at_payment.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/table_order/table_order.py').read())"

# the Order button prints the round it fired, and a table's back button asks
# before leaving dishes unsent: a kitchen ticket only ever printed by hand.
# restaurant/PATCH_MANIFEST is root-owned on this box, so these steps assert
# their own end state (same check assert_markers.py makes).
# check_globals.py fails the step if a patched function calls a global the
# module never defines — the failure a marker check cannot see.
COPY restaurant/patches/kitchen_autoprint.py /tmp/kitchen_autoprint.py
COPY restaurant/patches/check_globals.py /tmp/check_globals.py
RUN python3 /tmp/kitchen_autoprint.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/table_order/table_order.py').read())" \
 && python3 /tmp/check_globals.py apps/restaurant_management/restaurant_management/restaurant_management/doctype/table_order/table_order.py \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/pay-form-class.js \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/table-order-class.js \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/order-manage-class.js \
 && grep -q rm_kitchen_autoprint apps/restaurant_management/restaurant_management/restaurant_management/doctype/table_order/table_order.py \
 && grep -q rm_kitchen_autoprint apps/restaurant_management/restaurant_management/public/restaurant/js/pay-form-class.js \
 && grep -q rm_kitchen_autoprint apps/restaurant_management/restaurant_management/public/restaurant/js/table-order-class.js \
 && grep -q rm_kitchen_nudge apps/restaurant_management/restaurant_management/public/restaurant/js/order-manage-class.js

# the receipt and bill keep the page size and printable width proven on the
# till's paper (the bill's lives in order_account_80mm.html)
COPY restaurant/patches/receipt_80mm_auto.py /tmp/receipt_80mm_auto.py
RUN python3 /tmp/receipt_80mm_auto.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/house.py').read())" \
 && grep -q rm_receipt_80mm_auto apps/restaurant_management/restaurant_management/house.py \
 && grep -q rm_printable_72mm apps/restaurant_management/restaurant_management/restaurant_management/print_format/order_account/order_account.json

# rm_till_withdrawals: money an owner takes out of a till mid-shift, recorded on
# the phone page /till-withdrawal or from the till's Day dialog. It posts a
# journal entry, and the close takes it off the expected balance.
COPY --chown=frappe:frappe restaurant/patches/doctype/till_withdrawal apps/restaurant_management/restaurant_management/restaurant_management/doctype/till_withdrawal
COPY --chown=frappe:frappe restaurant/patches/www/ apps/restaurant_management/restaurant_management/www/
RUN python3 -c "import ast, json; ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/till_withdrawal/till_withdrawal.py').read()); ast.parse(open('apps/restaurant_management/restaurant_management/www/till_withdrawal.py').read()); json.load(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/till_withdrawal/till_withdrawal.json'))" \
 && python3 /tmp/check_globals.py apps/restaurant_management/restaurant_management/restaurant_management/doctype/till_withdrawal/till_withdrawal.py apps/restaurant_management/restaurant_management/www/till_withdrawal.py apps/restaurant_management/restaurant_management/house.py \
 && node --check apps/restaurant_management/restaurant_management/restaurant_management/doctype/till_withdrawal/till_withdrawal.js \
 && test "$(grep -c 'window.RM_close_day = {' apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js)" = 1

# rm_closing_once: one POS Closing Entry per shift. erpnext queued the job that
# posts a closing's books inside the closing's own transaction; since the daily
# report email (10 Oct) the job usually started before the commit, failed with
# "Could not find POS Closing Entry" and left the shift open, so the next close
# banked the same shift again. The job now waits for the commit, a second closing
# of a shift is refused (before_submit), and close/open day finish a stuck one.
COPY restaurant/patches/_patchlib.py /tmp/_patchlib.py
COPY restaurant/patches/closing_once.py /tmp/closing_once.py
RUN python3 /tmp/closing_once.py \
 && python3 -c "import ast; [ast.parse(open(p).read()) for p in ('apps/erpnext/erpnext/accounts/doctype/pos_invoice_merge_log/pos_invoice_merge_log.py', 'apps/restaurant_management/restaurant_management/hooks.py', 'apps/restaurant_management/restaurant_management/house.py')]" \
 && python3 /tmp/check_globals.py apps/restaurant_management/restaurant_management/house.py \
 && node --check apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js \
 && grep -q 'enqueue_after_commit=True' apps/erpnext/erpnext/accounts/doctype/pos_invoice_merge_log/pos_invoice_merge_log.py \
 && grep -q 'restaurant_management.house.refuse_second_closing' apps/restaurant_management/restaurant_management/hooks.py \
 && grep -q rm_closing_once apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js

# rm_whole_shift: the closing banks every bill rung into the shift, not only the opener's
COPY restaurant/patches/closing_whole_shift.py /tmp/closing_whole_shift.py
RUN python3 /tmp/closing_whole_shift.py \
 && python3 -c "import ast; ast.parse(open('apps/erpnext/erpnext/accounts/doctype/pos_closing_entry/pos_closing_entry.py').read())"

# rm_kitchen_stock: the kitchen's own paper sheet (Opening, Add, Sold, Staff, Discard,
# Closing) kept by the system, in portions. A paid bill issues its portions in the
# background just after it commits; purchases are recorded at the till and come off
# what the drawer should hold; inventory.py and house.py are copied in earlier steps.
COPY restaurant/patches/_patchlib.py /tmp/_patchlib.py
# the dish -> stock table every dish carries (Item > Kitchen stock used)
COPY --chown=frappe:frappe restaurant/patches/doctype/dish_stock_use apps/restaurant_management/restaurant_management/restaurant_management/doctype/dish_stock_use
COPY restaurant/patches/kitchen_stock.py /tmp/kitchen_stock.py
RUN python3 /tmp/kitchen_stock.py \
 && python3 -c "import json, ast; json.load(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/dish_stock_use/dish_stock_use.json')); ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/dish_stock_use/dish_stock_use.py').read())" \
 && python3 -c "import ast; [ast.parse(open(p).read()) for p in ('apps/restaurant_management/restaurant_management/hooks.py', 'apps/restaurant_management/restaurant_management/inventory.py', 'apps/restaurant_management/restaurant_management/house.py')]" \
 && python3 /tmp/check_globals.py apps/restaurant_management/restaurant_management/inventory.py apps/restaurant_management/restaurant_management/house.py \
 && node --check apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js \
 && grep -q 'restaurant_management.inventory.queue_consumption' apps/restaurant_management/restaurant_management/hooks.py \
 && grep -q 'window.RM_kitchen = {' apps/restaurant_management/restaurant_management/restaurant_management/page/restaurant_manage/restaurant_manage.js

COPY restaurant/patches/bill_matches_lines.py /tmp/bill_matches_lines.py
RUN python3 /tmp/bill_matches_lines.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/table_order/table_order.py').read())" \
 && python3 /tmp/check_globals.py apps/restaurant_management/restaurant_management/restaurant_management/doctype/table_order/table_order.py \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/order-item-class.js \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/table-order-class.js \
 && grep -q rm_atomic_item_write apps/restaurant_management/restaurant_management/restaurant_management/doctype/table_order/table_order.py \
 && grep -q rm_bill_waits_for_writes apps/restaurant_management/restaurant_management/public/restaurant/js/order-item-class.js \
 && grep -q rm_bill_waits_for_writes apps/restaurant_management/restaurant_management/public/restaurant/js/table-order-class.js \
 && grep -q rm_bill_total_from_lines apps/restaurant_management/restaurant_management/restaurant_management/print_format/order_account/order_account.json

COPY --chown=frappe:frappe restaurant/patches/whatsapp.py apps/restaurant_management/restaurant_management/whatsapp.py
COPY restaurant/patches/_patchlib.py /tmp/_patchlib.py
COPY restaurant/patches/whatsapp_hook.py /tmp/whatsapp_hook.py
RUN python3 /tmp/whatsapp_hook.py \
 && python3 -c "import ast; [ast.parse(open(p).read()) for p in ('apps/restaurant_management/restaurant_management/hooks.py', 'apps/restaurant_management/restaurant_management/whatsapp.py', 'apps/restaurant_management/restaurant_management/house.py')]" \
 && python3 /tmp/check_globals.py apps/restaurant_management/restaurant_management/whatsapp.py apps/restaurant_management/restaurant_management/house.py \
 && grep -q 'restaurant_management.whatsapp.Notification' apps/restaurant_management/restaurant_management/hooks.py

COPY --chown=frappe:frappe restaurant/patches/report_email.py apps/restaurant_management/restaurant_management/report_email.py
COPY restaurant/patches/report_email_hook.py /tmp/report_email_hook.py
RUN python3 /tmp/report_email_hook.py \
 && python3 -c "import ast; [ast.parse(open(p).read()) for p in ('apps/restaurant_management/restaurant_management/hooks.py', 'apps/restaurant_management/restaurant_management/report_email.py')]" \
 && python3 /tmp/check_globals.py apps/restaurant_management/restaurant_management/report_email.py \
 && grep -q 'restaurant_management.report_email.AutoEmailReport' apps/restaurant_management/restaurant_management/hooks.py

COPY restaurant/patches/sent_line_stays.py /tmp/sent_line_stays.py
RUN python3 /tmp/sent_line_stays.py \
 && python3 -c "import ast; ast.parse(open('apps/restaurant_management/restaurant_management/restaurant_management/doctype/table_order/table_order.py').read())" \
 && python3 /tmp/check_globals.py apps/restaurant_management/restaurant_management/restaurant_management/doctype/table_order/table_order.py \
 && node --check apps/restaurant_management/restaurant_management/public/restaurant/js/order-item-class.js

# LAST STEP, ON PURPOSE: a patch guard that matches the wrong thing skips
# silently and the bake still goes green. This asserts the end state instead.
COPY restaurant/PATCH_MANIFEST /tmp/PATCH_MANIFEST
COPY restaurant/patches/assert_markers.py /tmp/assert_markers.py
RUN python3 /tmp/assert_markers.py
