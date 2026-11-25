# Security policy

## Reporting a vulnerability

Please do not open a public issue for a security problem. Report it privately
through GitHub's [Security Advisories](https://github.com/markemicek/humblebundle.py/security/advisories/new)
("Report a vulnerability"), which keeps the report visible only to the
maintainers until a fix is ready.

Include:

- what the issue is and why it matters,
- the smallest reproduction you can manage,
- the version (`humblebundle --version`) and Python version,
- whether the problem needs a signed-in session.

You can expect an acknowledgement within a few days. Please give us a chance to
release a fix before disclosing publicly.

## Scope

This package handles credentials and purchase data, so the following are
security issues rather than bugs:

- a password, cookie value, session token or product key appearing in a
  traceback, a log line, `repr()` output or `to_dict()` output without
  `include_secrets=True`;
- a secret accepted as a command-line argument;
- a download writing outside the destination directory;
- a session accepted after it was revoked, or a credential leaked between two
  `SessionManager` instances.

Issues that belong upstream (humblebundle.com itself, Ory, PyPI) should be
reported to those projects.

## Supported versions

Fixes land in the latest released version. Older releases are not patched.
