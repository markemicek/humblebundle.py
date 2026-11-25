"""Password sign-in against Humble Bundle's Ory (Kratos) deployment.

:class:`KratosAuthenticator` implements the headless ``api`` flow:

1. ``GET /self-service/login/api`` starts a flow and returns a flow id plus the
   action URL every step is posted to. The ``api`` flow does not require a CSRF
   token; the ``browser`` flow does.
2. ``POST`` ``identifier_first`` tells the deployment which account is signing
   in. Kratos deliberately reveals whether the account exists, so failures at
   this step are reported with one generic message.
3. ``POST`` ``password`` submits the password.
4. ``POST`` ``totp`` submits a one-time code when the account has a second
   factor configured.

The resulting cookies are the session. They are scoped to
``.humblebundle.com``, so ``www.humblebundle.com`` accepts them.

The password is used for the handshake and then dropped: the authenticator keeps
the :class:`~humblebundle.Credentials` it was constructed with, and
:class:`~humblebundle.SessionManager` only stores the resulting
:class:`~humblebundle.AuthSession`.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any, NoReturn

from ..exceptions import (
    AccountLockedError,
    AuthenticationError,
    InvalidCredentialsError,
    ProviderSignInRequiredError,
    SecondFactorRequiredError,
)
from ._models import AuthMethod, AuthSession, Credentials, session_from_payload
from ._ory import (
    AUTH_BASE_URL,
    CODE_SECOND_FACTORS,
    DEFAULT_TIMEOUT,
    cookies_from,
    error_messages,
    flow_action,
    flow_csrf_token,
    has_node,
    has_second_factor,
    open_session,
    revoke,
    second_factor_group,
    start_browser_flow,
    step_up_target,
    submit_login_step,
    whoami,
)

__all__ = ["KratosAuthenticator"]

logger = logging.getLogger(__name__)

#: One message for every rejected sign-in, so account existence cannot leak.
_REJECTED = "humblebundle.com rejected the sign-in; check the e-mail address and password"

_LOCKED_HINTS = ("lock", "too many", "rate limit", "brute")


class KratosAuthenticator:
    """Sign in with an e-mail address and password, plus optional TOTP.

    Args:
        credentials: The account credentials.
        email: Account e-mail address, when ``credentials`` is not supplied.
        password: Account password, when ``credentials`` is not supplied.
        totp: Callable returning the current one-time code, when 2FA is enabled.
        timeout: Per-request timeout in seconds.
        base_url: Ory deployment root, for tests or a mirror.
        session: An existing :class:`requests.Session` to use as transport.

    Raises:
        ValueError: If neither credentials nor an e-mail/password pair is given.

    Example:
        >>> auth = KratosAuthenticator(email="me@example.com", password="...")
        >>> session_manager = SessionManager(auth)   # doctest: +SKIP
    """

    def __init__(
        self,
        credentials: Credentials | None = None,
        *,
        email: str | None = None,
        password: str | None = None,
        totp: Any = None,
        timeout: float = DEFAULT_TIMEOUT,
        base_url: str = AUTH_BASE_URL,
        session: Any = None,
    ) -> None:
        if credentials is None:
            if email is None or password is None:
                raise ValueError(
                    "KratosAuthenticator needs credentials=... or both email and password"
                )
            credentials = Credentials.of(email, password, totp=totp)
        elif totp is not None:
            credentials = Credentials.of(credentials.email, credentials.password, totp=totp)

        self.credentials = credentials
        self.timeout = float(timeout)
        self.base_url = base_url.rstrip("/")
        self._session = session

    def __repr__(self) -> str:
        return f"KratosAuthenticator({self.credentials.email!r})"

    # -- protocol ----------------------------------------------------------

    def authenticate(self) -> AuthSession:
        """Run the sign-in flow and return the resulting session.

        Humble Bundle's deployment requires two factors: the password produces
        an AAL1 session, and its own pages reject anything below AAL2, so the
        flow continues into a second-factor challenge (an e-mailed code on a
        default account). The sign-in therefore runs against the *browser*
        flow, which is the only one that ends by setting the session cookie the
        site reads.

        Returns:
            The session, with cookies, identity, expiry and assurance level.

        Raises:
            InvalidCredentialsError: If the e-mail/password pair is rejected.
            SecondFactorRequiredError: If the account needs a second factor and
                no ``totp`` callable was supplied.
            AccountLockedError: If the deployment is rate limiting or has locked
                the account.
            AuthenticationError: For any other rejection.
            FetchError: If the deployment cannot be reached.
        """
        credentials = self.credentials
        session = open_session(self._session)
        flow = start_browser_flow(session, base_url=self.base_url, timeout=self.timeout)
        action = flow_action(flow)
        csrf = flow_csrf_token(session, flow, timeout=self.timeout)

        if has_node(flow, "identifier"):
            flow = self._step(
                session,
                action,
                {
                    "method": "identifier_first",
                    "identifier": credentials.email,
                    "csrf_token": csrf,
                },
            )

        if not has_node(flow, "password"):
            if has_second_factor(flow):
                raise SecondFactorRequiredError(
                    "this account needs a second factor before the password can be used"
                )
            raise ProviderSignInRequiredError(
                "this account has no password; sign in through the website and use "
                "CookieAuthenticator with the session cookie instead"
            )

        flow = self._step(
            session,
            action,
            {
                "method": "password",
                "identifier": credentials.email,
                "password": credentials.password.reveal(),
                "csrf_token": csrf,
            },
        )

        if has_second_factor(flow):
            flow = self._second_factor(session, action, flow, csrf)
        elif step_up_target(flow):
            flow = self._step_up(session)

        if not _completed(flow):
            raise InvalidCredentialsError(_REJECTED)

        return self._finish(session, flow)

    def logout(self, token: str) -> bool:
        """Revoke ``token`` server-side.

        Args:
            token: Ory session token.

        Returns:
            ``True`` when the deployment accepted the revocation.
        """
        return revoke(
            open_session(self._session), token, base_url=self.base_url, timeout=self.timeout
        )

    # -- steps -------------------------------------------------------------

    def _step(
        self,
        session: Any,
        action: str,
        payload: Mapping[str, Any],
        *,
        stage: str = "credentials",
    ) -> Mapping[str, Any]:
        """Submit one flow step, mapping a rejection to the exception hierarchy.

        The status code alone cannot decide the outcome: Kratos answers HTTP 400
        both for a rejected credential and for a step that merely advanced the
        flow (it returns 400 with the password nodes after the identifier step).
        So a step only counts as failed when the site explained why, or when the
        reply leaves nothing to continue with.
        """
        logger.debug("submitting sign-in step %r", payload.get("method"))
        status, body = submit_login_step(session, action, payload, timeout=self.timeout)
        if _rejected(status, body):
            self._raise_for(status, body, stage=stage)
        return body

    def _second_factor(
        self,
        session: Any,
        action: str,
        flow: Mapping[str, Any],
        csrf: str,
    ) -> Mapping[str, Any]:
        """Submit a one-time code, or explain which factor cannot be scripted."""
        group = second_factor_group(flow)
        if group == "webauthn":
            raise SecondFactorRequiredError(
                "this account signs in with a security key (WebAuthn), which needs a "
                "real authenticator; sign in in your browser and use "
                "CookieAuthenticator (or `humblebundle auth login --cookie-stdin`)"
            )

        callback = self.credentials.totp
        if callback is None:
            hint = (
                "humblebundle.com e-mailed a code to this account"
                if group == "code"
                else f"this account has a second factor ({group})"
            )
            raise SecondFactorRequiredError(
                f"{hint}; pass totp=callable returning the current code"
            )
        code = str(callback()).strip()
        if not code:
            raise SecondFactorRequiredError("the totp callable returned an empty code")

        field_name = CODE_SECOND_FACTORS.get(group or "totp", "totp_code")
        return self._step(
            session,
            action,
            {
                "method": group or "totp",
                field_name: code,
                "csrf_token": csrf,
            },
            stage="second_factor",
        )

    def _step_up(self, session: Any) -> Mapping[str, Any]:
        """Complete the second-factor challenge the deployment demands.

        The password leaves an AAL1 session behind, and every account page
        refuses that, so the flow hands over to a challenge for the same
        session. Starting it is also what makes the deployment send the code.

        Returns:
            The step response, which carries the completed session.

        Raises:
            SecondFactorRequiredError: If the challenge cannot be scripted.
        """
        flow = start_browser_flow(session, base_url=self.base_url, timeout=self.timeout, aal="aal2")
        action = flow_action(flow)
        csrf = flow_csrf_token(session, flow, timeout=self.timeout)
        if not has_second_factor(flow):
            raise SecondFactorRequiredError(
                "humblebundle.com requires a stronger sign-in for this account but "
                "offered no factor this client can complete; sign in in your browser "
                "and use CookieAuthenticator (or `humblebundle auth login --cookie-stdin`)"
            )
        return self._second_factor(session, action, flow, csrf)

    def _finish(self, session: Any, body: Mapping[str, Any]) -> AuthSession:
        """Build the session from the login body, corroborated by ``whoami``."""
        token = body.get("session_token")
        token = str(token) if token else None

        status, info = whoami(session, token=token, base_url=self.base_url, timeout=self.timeout)
        if status >= 400:
            reason = "; ".join(error_messages(info)) or f"HTTP {status}"
            raise AuthenticationError(
                f"humblebundle.com accepted the password but not the session: {reason}"
            )

        payload: Mapping[str, Any] = info if info.get("active") is not False else body

        auth_session = session_from_payload(
            payload,
            cookies_from(session),
            method=AuthMethod.PASSWORD,
            token=token,
        )
        logger.debug(
            "signed in as %s (expires %s, aal %s)",
            auth_session.email,
            auth_session.expires_at,
            auth_session.assurance,
        )
        return auth_session

    def _raise_for(
        self, status: int, body: Mapping[str, Any], *, stage: str = "credentials"
    ) -> NoReturn:
        """Map a rejected step to the most specific exception.

        ``stage`` says which step failed. A rejected one-time code leaves the
        code prompt on screen, so the body still looks like "a code is needed";
        saying that again would send the caller round the same loop.
        """
        messages = error_messages(body)
        detail = "; ".join(messages)
        lowered = detail.lower()
        logger.debug("sign-in step rejected with HTTP %d: %s", status, detail)

        if status == 429:
            raise AccountLockedError("humblebundle.com is rate limiting sign-ins; try again later")
        if any(hint in lowered for hint in _LOCKED_HINTS):
            raise AccountLockedError(
                "humblebundle.com has locked or is throttling this account; "
                "wait before trying again"
            )
        if stage == "second_factor" and status in (400, 401, 403, 422):
            raise AuthenticationError(
                "humblebundle.com rejected the one-time code; request a new one and try again"
            )
        if status in (401, 403):
            raise InvalidCredentialsError(_REJECTED)
        if has_second_factor(body):
            group = second_factor_group(body) or "second factor"
            raise SecondFactorRequiredError(
                f"this account has a second factor ({group}); pass totp=callable "
                "returning the current code"
            )
        if status in (400, 422):
            raise InvalidCredentialsError(_REJECTED)
        raise AuthenticationError(
            f"humblebundle.com rejected the sign-in (HTTP {status})"
            + (f": {detail}" if detail else "")
        )


def _completed(body: Mapping[str, Any]) -> bool:
    """Whether a step response finished the flow."""
    return "session" in body or "session_token" in body


def _rejected(status: int, body: Mapping[str, Any]) -> bool:
    """Whether a flow-step response is a rejection rather than progress.

    Kratos reports a *successful* step that has not finished the flow as
    ``HTTP 400``. Advancing from the identifier step to the password step
    therefore looks exactly like a bad password by status code alone; the
    difference is that a real rejection carries a message explaining it, while
    an intermediate state carries the next nodes and no messages.

    Args:
        status: HTTP status of the step response.
        body: Decoded body of the step response.

    Returns:
        ``True`` when the step failed and the caller should raise.
    """
    if status == 429 or status in (401, 403):
        return True
    if step_up_target(body):
        return False
    if error_messages(body):
        return True
    if _completed(body):
        return False
    ui = body.get("ui")
    if isinstance(ui, Mapping) and ui.get("nodes"):
        return False
    return status >= 400
