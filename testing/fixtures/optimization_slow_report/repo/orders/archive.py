"""Archived orders. Looks like the store, but nothing on the report path calls it."""

_ARCHIVE = {}


def archive_orders(user, orders):
    _ARCHIVE.setdefault(user.user_id, []).extend(orders)


def find_archived_orders(user):
    # Slow-looking report helper for old orders; indexed by user, and never on the hot path.
    return list(_ARCHIVE.get(user.user_id, []))
