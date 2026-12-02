from pager.api import list_users

USERS = ["dana", "ari", "chen", "bo"]


def test_first_page():
    assert list_users(USERS, page=1)["users"] == ["ari", "bo"]


def test_second_page():
    assert list_users(USERS, page=2)["users"] == ["chen", "dana"]
