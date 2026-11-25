"""Tests for the sign-in options shared by the catalogue commands, and ``session``.

The CLI has to serve two audiences: people who never sign in (the public pages
are enough) and people who do (so the site's session has to outlive a single
command). These tests pin both paths, and pin that neither writes to disk.
"""

from __future__ import annotations

from typing import Any

import pytest

import humblebundle.cli as cli
from humblebundle import AuthenticationError, KratosAuthenticator, SessionExpiredError
from test_cli import BUNDLES, FakeClient


class FakeManager:
    """A stand-in for :class:`humblebundle.SessionManager`."""

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.fail_after_sign_in = False
        self.session = object()
        self.authentications = 0
        self.forced = 0
        self.logouts = 0
        self.stopped = False

    def ensure_valid(self, *, force: bool = False) -> Any:
        if force:
            self.forced += 1
        if self.fail:
            raise AuthenticationError("no session for you")
        # The loop signs in once at start-up; make only *later* attempts fail,
        # the way a mistyped one-time code would.
        if force and self.fail_after_sign_in and self.forced > 1:
            raise AuthenticationError("the one-time code was wrong")
        self.authentications += 1
        return self.session

    def logout(self) -> bool:
        self.logouts += 1
        self.fail = True
        return True

    def status(self) -> Any:
        return None

    def stop(self) -> None:
        self.stopped = True

    @property
    def current(self) -> Any:
        return None if self.fail else self.session


@pytest.fixture
def quiet_status(monkeypatch) -> None:
    """Replace the status printer, which wants a real ``AuthStatus``."""
    monkeypatch.setattr(cli, "_print_status", lambda *args, **kwargs: None)


@pytest.fixture
def scripted_input(monkeypatch):
    """Feed the interactive prompt a script and record what it consumed."""

    def install(*lines: str) -> list[str]:
        pending = list(lines)
        seen: list[str] = []

        def fake_input(prompt: str = "") -> str:
            seen.append(prompt)
            if not pending:
                raise EOFError
            return pending.pop(0)

        monkeypatch.setattr("builtins.input", fake_input)
        return seen

    return install


def test_signed_out_commands_need_no_credentials() -> None:
    """No sign-in option means no manager, so the public pages still work."""
    args = cli.build_parser().parse_args(["bundles", "list", "games"])

    assert cli._client_auth(args) is None


def test_the_global_email_option_builds_a_sign_in(monkeypatch) -> None:
    """A sign-in flag on the root parser reaches the manager."""
    monkeypatch.setattr(cli, "_stdin_value", lambda label: "hunter2")
    args = cli.build_parser().parse_args(
        ["--email", "me@example.com", "--password-stdin", "bundles", "list", "games"]
    )

    manager = cli._client_auth(args)

    assert manager is not None
    assert isinstance(manager.authenticator, KratosAuthenticator)
    assert manager.authenticator.credentials.email == "me@example.com"
    assert manager._keep_alive is False


def test_keep_alive_reaches_the_manager(monkeypatch) -> None:
    """``--keep-alive`` asks the manager to renew the session in the background."""
    monkeypatch.setattr(cli, "_stdin_value", lambda label: "cookie-value")
    args = cli.build_parser().parse_args(["--cookie-stdin", "--keep-alive", "bundles", "list"])

    manager = cli._client_auth(args)

    assert manager is not None
    assert manager._keep_alive is True


def test_a_signed_in_command_hands_the_manager_to_the_client(monkeypatch, capsys) -> None:
    """The manager is built once and given to the client, not re-authenticated."""
    manager: Any = FakeManager()
    seen: dict[str, Any] = {}
    monkeypatch.setattr(cli, "_client_auth", lambda args, **kwargs: manager)

    def factory(**kwargs: Any) -> FakeClient:
        seen.update(kwargs)
        return FakeClient()

    monkeypatch.setattr(cli, "HumbleBundleClient", factory)

    assert cli.main(["--email", "me@example.com", "bundles", "list"]) == 0
    assert seen["auth"] is manager
    capsys.readouterr()


def test_a_command_still_fails_cleanly_when_sign_in_fails(monkeypatch, capsys) -> None:
    """A rejected password exits 3 with a message rather than a traceback."""

    def explode(args: Any, **kwargs: Any) -> Any:
        raise AuthenticationError("wrong password")

    monkeypatch.setattr(cli, "_client_auth", explode)

    assert cli.main(["--email", "me@example.com", "bundles", "list"]) == cli.EXIT_AUTH
    assert "wrong password" in capsys.readouterr().err


def test_session_refuses_to_start_without_credentials(capsys) -> None:
    """``session`` is meaningless signed out, and says so."""
    assert cli.main(["session"]) == cli.EXIT_AUTH
    assert "--email" in capsys.readouterr().err


def test_session_runs_commands_against_one_session(
    monkeypatch, capsys, quiet_status, scripted_input
) -> None:
    """One sign-in serves many commands, and the session is released at the end."""
    manager = FakeManager()
    client = FakeClient()
    monkeypatch.setattr(cli, "_client_auth", lambda args, **kwargs: manager)
    monkeypatch.setattr(cli, "HumbleBundleClient", lambda **kwargs: client)
    scripted_input("bundles list games", "choices list", "quit")

    assert cli.main(["session", "--email", "me@example.com"]) == 0

    # A single sign-in, reused by both commands.
    assert manager.authentications == 1
    assert client.calls == [("bundles", ["games"]), ("choices", None, None)]
    assert manager.stopped is True
    capsys.readouterr()


def test_session_survives_a_command_that_fails(
    monkeypatch, capsys, quiet_status, scripted_input
) -> None:
    """A failed command reports and returns to the prompt instead of ending it."""
    manager = FakeManager()
    client = FakeClient()

    def boom(categories=None):
        raise cli.HumbleBundleError("site is down")

    client.bundles = boom  # type: ignore[method-assign]
    monkeypatch.setattr(cli, "_client_auth", lambda args, **kwargs: manager)
    monkeypatch.setattr(cli, "HumbleBundleClient", lambda **kwargs: client)
    scripted_input("bundles list", "session", "quit")

    assert cli.main(["session", "--email", "me@example.com"]) == 0

    captured = capsys.readouterr()
    assert "site is down" in captured.err
    assert "already inside a session" in captured.err
    assert manager.stopped is True


def test_session_reports_the_status_on_demand(
    monkeypatch, capsys, quiet_status, scripted_input
) -> None:
    """``status`` re-validates rather than trusting the cached session."""
    manager = FakeManager()
    monkeypatch.setattr(cli, "_client_auth", lambda args, **kwargs: manager)
    monkeypatch.setattr(cli, "HumbleBundleClient", lambda **kwargs: FakeClient())
    scripted_input("status", "quit")

    assert cli.main(["session", "--email", "me@example.com"]) == 0

    # Once to sign in, once for the status command.
    assert manager.authentications == 2
    capsys.readouterr()


def test_session_stops_the_manager_when_signing_in_fails(monkeypatch, capsys, quiet_status) -> None:
    """A rejected sign-in releases the manager instead of leaving it running."""
    manager = FakeManager(fail=True)
    monkeypatch.setattr(cli, "_client_auth", lambda args, **kwargs: manager)

    assert cli.main(["session", "--email", "me@example.com"]) == cli.EXIT_AUTH
    assert "no session for you" in capsys.readouterr().err
    assert manager.stopped is True


def test_session_end_of_input_ends_it(monkeypatch, capsys, quiet_status, scripted_input) -> None:
    """Piping input into the command exits cleanly."""
    manager = FakeManager()
    monkeypatch.setattr(cli, "_client_auth", lambda args, **kwargs: manager)
    monkeypatch.setattr(cli, "HumbleBundleClient", lambda **kwargs: FakeClient())
    scripted_input()

    assert cli.main(["session", "--email", "me@example.com"]) == 0
    assert manager.stopped is True
    capsys.readouterr()


def test_the_session_never_writes_a_session_file(
    monkeypatch, tmp_path, capsys, quiet_status, scripted_input
) -> None:
    """Nothing reaches the disk: the session lives in the process only."""
    monkeypatch.chdir(tmp_path)
    manager = FakeManager()
    monkeypatch.setattr(cli, "_client_auth", lambda args, **kwargs: manager)
    monkeypatch.setattr(cli, "HumbleBundleClient", lambda **kwargs: FakeClient())
    scripted_input("bundles list games", "quit")

    cli.main(["session", "--email", "me@example.com"])

    assert list(tmp_path.iterdir()) == []
    capsys.readouterr()


def test_the_public_catalogue_still_works_signed_out(monkeypatch, capsys) -> None:
    """Sanity check: the same client still serves the public pages."""
    monkeypatch.setattr(cli, "_build_client", lambda args: FakeClient(products=BUNDLES))

    assert cli.main(["bundles", "list", "--json"]) == 0
    first = BUNDLES.first
    assert first is not None
    assert first.title in capsys.readouterr().out


# -- every CLI feature is reachable from the prompt ---------------------------


def test_session_serves_every_data_command(
    monkeypatch, capsys, quiet_status, scripted_input
) -> None:
    """Each catalogue command runs, in order, against the one session."""
    manager = FakeManager()
    client = FakeClient()
    monkeypatch.setattr(cli, "_client_auth", lambda args, **kwargs: manager)
    monkeypatch.setattr(cli, "HumbleBundleClient", lambda **kwargs: client)
    scripted_input(
        "bundles list books",
        "bundles show survival-fittest",
        "bundles items survival-fittest",
        "choices list",
        "store list store/page/summer-sale --section featured-deals",
        "store show cult-of-the-lamb",
        'store search "cult of the lamb"',
        "quit",
    )

    assert cli.main(["session", "--email", "me@example.com"]) == 0

    # Every prompt line reached the client, in order.
    assert [call[0] for call in client.calls] == [
        "bundles",
        "bundle",
        "items",
        "choices",
        "store",
        "store_product",
        "store_search",
    ]
    assert client.calls[0] == ("bundles", ["books"])
    assert client.calls[3] == ("choices", None, None)
    assert client.calls[4] == ("store", "store/page/summer-sale")
    assert client.calls[5] == ("store_product", "cult-of-the-lamb", None)
    assert client.calls[6][0:2] == ("store_search", "cult of the lamb")
    assert manager.authentications == 1
    capsys.readouterr()


def test_session_shows_the_schema(monkeypatch, capsys, quiet_status, scripted_input) -> None:
    """``schema`` is local, so it works without touching the network."""
    manager = FakeManager()
    client = FakeClient()
    monkeypatch.setattr(cli, "_client_auth", lambda args, **kwargs: manager)
    monkeypatch.setattr(cli, "HumbleBundleClient", lambda **kwargs: client)
    scripted_input("schema --indent 0", "quit")

    assert cli.main(["session", "--email", "me@example.com"]) == 0

    assert '"Bundle"' in capsys.readouterr().out
    assert client.calls == []


def test_session_shows_the_version(monkeypatch, capsys, quiet_status, scripted_input) -> None:
    """``version`` behaves as it does outside a session."""
    manager = FakeManager()
    monkeypatch.setattr(cli, "_client_auth", lambda args, **kwargs: manager)
    monkeypatch.setattr(cli, "HumbleBundleClient", lambda **kwargs: FakeClient())
    scripted_input("version", "quit")

    assert cli.main(["session", "--email", "me@example.com"]) == 0

    assert "humblebundle" in capsys.readouterr().out


def test_session_can_sign_in_again(monkeypatch, capsys, quiet_status, scripted_input) -> None:
    """``login`` re-runs the authenticator, so an expired session is renewed."""
    manager = FakeManager()
    monkeypatch.setattr(cli, "_client_auth", lambda args, **kwargs: manager)
    monkeypatch.setattr(cli, "HumbleBundleClient", lambda **kwargs: FakeClient())
    scripted_input("renew", "auth login", "quit")

    assert cli.main(["session", "--email", "me@example.com"]) == 0

    # sign-in at start-up, then two forced re-authentications.
    assert manager.authentications == 3
    assert manager.forced == 3
    capsys.readouterr()


def test_session_can_revoke_and_leave(monkeypatch, capsys, quiet_status, scripted_input) -> None:
    """``logout`` revokes the session and ends the prompt rather than continuing."""
    manager = FakeManager()
    monkeypatch.setattr(cli, "_client_auth", lambda args, **kwargs: manager)
    monkeypatch.setattr(cli, "HumbleBundleClient", lambda **kwargs: FakeClient())
    scripted_input("logout", "bundles list")

    assert cli.main(["session", "--email", "me@example.com"]) == 0

    assert manager.logouts == 1
    assert manager.stopped is True
    out = capsys.readouterr().out
    assert "session revoked" in out
    assert "leaving the prompt" in out


def test_session_keeps_going_when_auth_fails(
    monkeypatch, capsys, quiet_status, scripted_input
) -> None:
    """A refused re-authentication reports and returns to the prompt."""
    manager = FakeManager()
    monkeypatch.setattr(cli, "_client_auth", lambda args, **kwargs: manager)
    monkeypatch.setattr(cli, "HumbleBundleClient", lambda **kwargs: FakeClient())

    def boom(*args: Any, **kwargs: Any) -> Any:
        raise AuthenticationError("the one-time code was wrong")

    monkeypatch.setattr(cli, "_session_auth", boom)
    scripted_input("status", "quit")

    assert cli.main(["session", "--email", "me@example.com"]) == 0
    assert "the one-time code was wrong" in capsys.readouterr().err


def test_a_failed_login_keeps_the_session_and_says_so(
    monkeypatch, capsys, quiet_status, scripted_input
) -> None:
    """A typo in a one-time code must not cost a session that still works."""
    manager = FakeManager()
    manager.fail_after_sign_in = True
    monkeypatch.setattr(cli, "_client_auth", lambda args, **kwargs: manager)
    monkeypatch.setattr(cli, "HumbleBundleClient", lambda **kwargs: FakeClient())
    scripted_input("login", "bundles list", "quit")

    assert cli.main(["session", "--email", "me@example.com"]) == 0

    out = capsys.readouterr().out
    assert "the existing session is untouched" in out
    assert manager.stopped is True


def test_an_expired_session_says_how_to_recover(
    monkeypatch, capsys, quiet_status, scripted_input
) -> None:
    """Expiry is reported with the fix, and the prompt survives it."""
    manager = FakeManager()
    client = FakeClient()

    def expired(categories=None):
        raise SessionExpiredError("the site rejected the session")

    client.bundles = expired  # type: ignore[method-assign]
    monkeypatch.setattr(cli, "_client_auth", lambda args, **kwargs: manager)
    monkeypatch.setattr(cli, "HumbleBundleClient", lambda **kwargs: client)
    scripted_input("bundles list", "quit")

    assert cli.main(["session", "--email", "me@example.com"]) == 0

    out = capsys.readouterr().out
    assert "type 'login' to sign in again" in out
    assert manager.stopped is True


def test_an_unexpected_error_does_not_end_the_session(
    monkeypatch, capsys, quiet_status, scripted_input
) -> None:
    """Even a plain bug in one command is contained rather than fatal."""
    manager = FakeManager()
    client = FakeClient()

    def broken(categories=None):
        raise RuntimeError("a bug, not a site error")

    client.bundles = broken  # type: ignore[method-assign]
    monkeypatch.setattr(cli, "_client_auth", lambda args, **kwargs: manager)
    monkeypatch.setattr(cli, "HumbleBundleClient", lambda **kwargs: client)
    scripted_input("bundles list", "choices list", "quit")

    assert cli.main(["session", "--email", "me@example.com"]) == 0

    assert "a bug, not a site error" in capsys.readouterr().err
    assert ("choices", None, None) in client.calls
    assert manager.stopped is True


def test_ctrl_c_at_the_prompt_ends_the_session(monkeypatch, capsys, quiet_status) -> None:
    """ctrl-c at the prompt is the documented way out."""
    manager = FakeManager()
    monkeypatch.setattr(cli, "_client_auth", lambda args, **kwargs: manager)
    monkeypatch.setattr(cli, "HumbleBundleClient", lambda **kwargs: FakeClient())

    def interrupt(prompt: str = "") -> str:
        raise KeyboardInterrupt

    monkeypatch.setattr("builtins.input", interrupt)

    assert cli.main(["session", "--email", "me@example.com"]) == 0
    assert manager.stopped is True


def test_ctrl_c_during_a_command_cancels_only_the_command(
    monkeypatch, capsys, quiet_status, scripted_input
) -> None:
    """An interrupted request leaves the session usable."""
    manager = FakeManager()
    client = FakeClient()
    calls = {"count": 0}
    original = client.bundles

    def flaky(categories=None):
        calls["count"] += 1
        if calls["count"] == 1:
            raise KeyboardInterrupt
        return original(categories)

    client.bundles = flaky  # type: ignore[method-assign]
    monkeypatch.setattr(cli, "_client_auth", lambda args, **kwargs: manager)
    monkeypatch.setattr(cli, "HumbleBundleClient", lambda **kwargs: client)
    scripted_input("bundles list", "bundles list", "quit")

    assert cli.main(["session", "--email", "me@example.com"]) == 0

    assert "cancelled" in capsys.readouterr().out
    assert calls["count"] == 2
    assert manager.stopped is True
