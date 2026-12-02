"""API layer."""

from pager import service


def list_users(users, page=1):
    return {"page": page, "users": service.fetch_page(users, page)}
