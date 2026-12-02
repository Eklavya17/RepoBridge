"""Paging helpers. Pages are numbered from 1."""


def offset_for(page, size):
    return page * size


def page_slice(items, page, size):
    start = offset_for(page, size)
    return items[start : start + size]
