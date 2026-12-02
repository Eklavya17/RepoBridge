"""User service."""

from pager import pagination


def fetch_page(users, page, size=2):
    return pagination.page_slice(sorted(users), page, size)
