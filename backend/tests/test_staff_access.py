"""Staff see every participant; only the recruiter or an admin changes them."""

import pytest
from fastapi import HTTPException

from core import roles


class _Query:
    def __init__(self, rows):
        self.rows = rows

    def select(self, *_a):
        return self

    def eq(self, column, value):
        return _Query([r for r in self.rows if r.get(column) == value])

    def in_(self, column, values):
        return _Query([r for r in self.rows if r.get(column) in values])

    def limit(self, n):
        return _Query(self.rows[:n])

    def execute(self):
        return type("Resp", (), {"data": self.rows})()


class _Sb:
    def __init__(self, **tables):
        self.tables = tables

    def table(self, name):
        return _Query(self.tables[name])


def _sb(**extra):
    return _Sb(UserRoles=[
        {"user_id": "A001", "role": "participant", "coordinator_id": "mine@x.test"},
        {"user_id": "A002", "role": "participant", "coordinator_id": "other@x.test"},
    ], **extra)


def test_a_coordinator_changes_only_their_own_recruits():
    roles.ensure_can_manage(_sb(), "coordinator", "mine@x.test", "A001")
    for participant in ("A002", "A999", None):
        with pytest.raises(HTTPException) as refused:
            roles.ensure_can_manage(_sb(), "coordinator", "mine@x.test", participant)
        assert refused.value.status_code == 403


def test_an_admin_changes_anyone():
    roles.ensure_can_manage(_sb(), "admin", "boss@x.test", "A002")
    assert roles.can_manage("admin", "boss@x.test", "other@x.test")
    assert not roles.can_manage("coordinator", "mine@x.test", "other@x.test")


def test_no_status_row_or_no_table_means_active():
    assert roles.participant_status(_sb(ParticipantStatus=[]), "A001") == "active"
    assert roles.participant_status(_sb(), "A001") == "active"


def test_a_participant_who_left_gets_no_new_plans(monkeypatch):
    sb = _sb(ParticipantStatus=[{"user_id": "A001", "status": "discontinued"}])
    monkeypatch.setattr(roles, "get_supabase", lambda: sb)
    monkeypatch.setattr(roles, "is_user_active", lambda _user: True)
    assert not roles.gets_plans("A001")
    assert roles.gets_plans("A002")
