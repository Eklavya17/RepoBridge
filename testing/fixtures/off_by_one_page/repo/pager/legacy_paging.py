"""Old paging code kept for reference. Not called anywhere (a retrieval decoy)."""


def offset(page, size):
    # page offset for 1-based pages
    return (page - 1) * size
