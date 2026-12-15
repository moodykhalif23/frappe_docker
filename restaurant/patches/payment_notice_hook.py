import sys

sys.path.insert(0, "/tmp")
from _patchlib import block  # noqa: E402

block("apps/restaurant_management/restaurant_management/hooks.py", "payment_notice", '''
app_include_js.append("/assets/restaurant_management/notice/payment-notice.js")
app_include_css.append("/assets/restaurant_management/notice/payment-notice.css")
''', header="#")
