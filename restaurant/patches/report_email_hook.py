import sys

sys.path.insert(0, "/tmp")
from _patchlib import block  # noqa: E402

HOOKS = "apps/restaurant_management/restaurant_management/hooks.py"

block(HOOKS, "report_email", '''
override_doctype_class = globals().get("override_doctype_class") or {}
override_doctype_class["Auto Email Report"] = "restaurant_management.report_email.AutoEmailReport"
''', header="#")
