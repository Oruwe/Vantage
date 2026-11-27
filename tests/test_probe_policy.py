"""Regression tests for probe policy gating.

The original implementation failed open: with a repo allowlist configured, an
empty ``repo_hint`` skipped the check and returned ALLOWED, and the match used
substring containment (``"secret" in "not-secret-repo"``). Both are privacy
bugs — this file pins the fail-closed, segment-aware behaviour.
"""
from __future__ import annotations

from datetime import datetime

from ghost_daemon.agents.probe_agent import ProbeAgent
from vantage.schemas import Channel, PolicyDecision, ProbeRequest, SharingPolicy


def _agent() -> ProbeAgent:
    # Avoid constructing cfg/llm/tailer: _check_policy only uses self helpers.
    return ProbeAgent.__new__(ProbeAgent)


def _policy(**kwargs) -> SharingPolicy:
    base = {"subscriber_id": "sub_alice", "channels": [Channel.LIVE_PROBE]}
    base.update(kwargs)
    return SharingPolicy(**base)


def _request(repo_hint: str = "") -> ProbeRequest:
    return ProbeRequest(subscriber_id="sub_alice", repo_hint=repo_hint)


def _check(policy: SharingPolicy, repo_hint: str = "") -> PolicyDecision:
    return _agent()._check_policy(policy, _request(repo_hint))


# ── Allowlist ────────────────────────────────────────────────────────────────


def test_allowlist_denies_empty_hint():
    assert _check(_policy(probe_repos_allow=["payments"])) == PolicyDecision.DENIED_BY_POLICY


def test_allowlist_allows_exact_match():
    assert _check(_policy(probe_repos_allow=["payments"]), "payments") == PolicyDecision.ALLOWED


def test_allowlist_allows_owner_qualified_match():
    assert _check(_policy(probe_repos_allow=["payments"]), "acme/payments") == PolicyDecision.ALLOWED


def test_allowlist_denies_non_matching_repo():
    assert _check(_policy(probe_repos_allow=["payments"]), "billing") == PolicyDecision.DENIED_BY_POLICY


def test_allowlist_is_not_substring_vulnerable():
    # "secret" must not match "not-secret-repo"
    assert (
        _check(_policy(probe_repos_allow=["secret"]), "not-secret-repo")
        == PolicyDecision.DENIED_BY_POLICY
    )


def test_allowlist_denies_partial_segment():
    # "pay" must not match "payments"
    assert _check(_policy(probe_repos_allow=["pay"]), "payments") == PolicyDecision.DENIED_BY_POLICY


# ── Denylist ─────────────────────────────────────────────────────────────────


def test_denylist_denies_empty_hint():
    assert _check(_policy(probe_repos_deny=["secret-repo"])) == PolicyDecision.DENIED_BY_POLICY


def test_denylist_denies_exact_match():
    assert (
        _check(_policy(probe_repos_deny=["secret-repo"]), "secret-repo")
        == PolicyDecision.DENIED_BY_POLICY
    )


def test_denylist_denies_owner_qualified_match():
    assert (
        _check(_policy(probe_repos_deny=["secret-repo"]), "acme/secret-repo")
        == PolicyDecision.DENIED_BY_POLICY
    )


def test_denylist_allows_unrelated_repo():
    assert _check(_policy(probe_repos_deny=["secret-repo"]), "payments") == PolicyDecision.ALLOWED


def test_denylist_is_not_substring_vulnerable():
    assert (
        _check(_policy(probe_repos_deny=["secret"]), "not-secret-repo")
        == PolicyDecision.ALLOWED
    )


# ── No lists ─────────────────────────────────────────────────────────────────


def test_no_lists_allows_any_hint():
    assert _check(_policy(), "anything") == PolicyDecision.ALLOWED


def test_no_lists_allows_empty_hint():
    assert _check(_policy()) == PolicyDecision.ALLOWED


# ── Channel + hours ──────────────────────────────────────────────────────────


def test_denies_when_live_probe_channel_disabled():
    policy = SharingPolicy(subscriber_id="sub_alice", channels=[])
    assert _check(policy, "payments") == PolicyDecision.DENIED_BY_POLICY


def test_denies_outside_probe_hours(monkeypatch):
    fixed = datetime(2026, 1, 1, 12, 0, 0)

    class _FakeDatetime:
        @staticmethod
        def now(tz=None):
            return fixed

    monkeypatch.setattr("ghost_daemon.agents.probe_agent.datetime", _FakeDatetime)
    policy = _policy(probe_hours_start=13, probe_hours_end=14)
    assert _check(policy, "payments") == PolicyDecision.DENIED_BY_POLICY


def test_allows_inside_probe_hours(monkeypatch):
    fixed = datetime(2026, 1, 1, 12, 0, 0)

    class _FakeDatetime:
        @staticmethod
        def now(tz=None):
            return fixed

    monkeypatch.setattr("ghost_daemon.agents.probe_agent.datetime", _FakeDatetime)
    policy = _policy(probe_hours_start=11, probe_hours_end=13)
    assert _check(policy, "payments") == PolicyDecision.ALLOWED


def test_allows_window_that_wraps_midnight(monkeypatch):
    fixed = datetime(2026, 1, 1, 2, 0, 0)

    class _FakeDatetime:
        @staticmethod
        def now(tz=None):
            return fixed

    monkeypatch.setattr("ghost_daemon.agents.probe_agent.datetime", _FakeDatetime)
    policy = _policy(probe_hours_start=22, probe_hours_end=6)
    assert _check(policy, "payments") == PolicyDecision.ALLOWED
