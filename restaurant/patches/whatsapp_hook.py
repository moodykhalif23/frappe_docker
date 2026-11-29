import sys

sys.path.insert(0, "/tmp")
from _patchlib import block  # noqa: E402

HOOKS = "apps/restaurant_management/restaurant_management/hooks.py"

block(HOOKS, "whatsapp_copy", '''
override_doctype_class = globals().get("override_doctype_class") or {}
override_doctype_class["Notification"] = "restaurant_management.whatsapp.Notification"
''', header="#")
