# AGENTS.md

Instructions for AI coding agents working **in this repository**. For instructions
on *using* the library, read [`llms.txt`](llms.txt) first — it is the compact API
reference. Human-oriented docs live in [`README.md`](README.md).

## What this project is

`humblebundle.py` is an unofficial, typed Python client for humblebundle.com.
It reads public page data only. Runtime code lives in `humblebundle/`, tests in
`tests/`.

## Ground rules

1. **No network in tests.** Every test must run offline. Build page fixtures with
   `tests/conftest.py::make_page` / `feed_page` and inject a fake source
   (`FakeSource` or the `source_factory` fixture) into `HumbleBundleClient`.
   Never call the live site from a test.
2. **Keep the layers separate.** Each module has exactly one job:
   * `_rsc.py` — Next.js flight payload → plain Python values. No Humble-specific
     knowledge, no model imports.
   * `_parser.py` — locate the blocks (`feedItems`, `tiers.bundleItems`,
     `subscriptionProducts`, `storeLayout`, `products` + `pagination`) inside
     resolved rows.
   * `models.py` — typed, frozen value objects and their `from_*` constructors.
   * `client.py` — orchestration of transport + parser + models. No parsing or
     URL/anomaly logic inline.
   * `_http.py` — transport concerns only (headers, timeout, retries, cookies,
     errors).
3. **Models are frozen dataclasses with `slots=True` and `kw_only=True`.**
   Fields must be declared at class level, typed, and carry
   `metadata={"doc": "..."}`, because `describe_models()` (and therefore
   `humblebundle schema`) publishes that metadata to users and AI agents.
   Skip fields from the public surface by prefixing the name with `_` (for
   example `Bundle._client`).
4. **`to_dict()` must stay JSON-serialisable.** Route new values through
   `_jsonable()` in `models.py`; never leak datetimes or `Money` objects.
5. **All public callables need Google-style docstrings** with `Args`, `Returns`
   and `Raises` where applicable, plus a short runnable example for anything a
   newcomer would call first. Doctest examples that need the network must be
   marked `# doctest: +SKIP`.
6. **Errors:** raise from `exceptions.py` only. `FetchError` carries `url` and
   `status_code`. Never swallow exceptions (the old `logger.Logger` decorator
   that did so has been removed on purpose).
7. **Logging:** use `logger.get_logger()`; never `print()` in library code, never
   configure handlers outside `logger.configure_logging()`.
8. **Compatibility:** `humblebundle.get.*`, the module-level helpers and
   `Bundle.stepin()` are part of the public contract. Deprecate before removing.
9. **Python floor is 3.10** (`pyproject.toml`). Keep annotations PEP 604 style
   (`str | None`) with `from __future__ import annotations`.
10. **Store search is a POST, not a GET.** It goes through
    `HttpClient.post_text()` (multipart, written with `http.client` because
    Cloudflare rejects `requests`/`urllib3` on that endpoint) and needs the
    Next.js server-action id from `_parser.search_action_from_script()`. Never
    "fix" this by switching the search call back to `requests`; check the live
    site first and keep the id cache/override (`store_search_action=`).
11. **Age gates are answered with a cookie**
    (`HttpClient.set_cookie("age_gate_verified_birthdate", ...)`), then the page
    is re-fetched. Tests must cover both the unlocked page and the
    `AgeVerificationError` path.

## When the site changes

Symptoms: `PageDataError` / `BundleNotFoundError` / `StoreProductNotFoundError`
in production, a 403 on store search, or fixtures no longer resembling real
HTML. Then:

1. Add a *fixture-first* test that reproduces the new payload in
   `tests/conftest.py` style (synthetic HTML with `self.__next_f.push`).
2. Fix `_rsc.py` if the flight framing changed, or `_parser.py` if only the
   location/shape of the block changed — prefer `_parser.py`.
3. Update `models.py` field mapping in the relevant `from_*` classmethod, keeping
   field names stable (add new fields, deprecate old ones).
4. Update `llms.txt` field tables and `CHANGELOG.md`.

## Commands

```bash
python -m pytest                 # hermetic suite
python -m pytest --cov=humblebundle
python -m ruff check .
python -m ruff format --check .
python -m mypy
```

Release helpers: `python build_release.py` then `pwsh ./publish.ps1` (builds
sdist/wheel and uploads via twine). `publish.ps1` picks the interpreter itself:
`-Python` / `HB_PYTHON` win when set, otherwise every candidate (`python` on PATH,
`py` launcher installs, per-user installs, Microsoft Store alias) is probed for
setuptools + wheel + twine and the first working one wins. That matters here —
`python` on PATH is Python 3.13 with no setuptools, while the Store Python 3.10
has setuptools 65, wheel and twine, which is what the normalization step in
`build_release.py` needs. `BUILD_PY` (Python) overrides the interpreter used by
`build_release.py` itself. Version lives in `humblebundle/__init__.py::__version__`
and is read by `pyproject.toml` (`dynamic = ["version"]`).

One-shot release: **Ctrl+Shift+B** runs `./deploy.ps1` (`.vscode/tasks.json`).
It asks for a commit message, commits everything, then asks whether to push the
branch to `origin` (answer `n` to keep the commit local), then offers to build
and upload to PyPI — enter the API token at the secure prompt, or answer `n` at
the question to skip the upload. Flags: `-Test` (TestPyPI), `-Push` (push
without asking), `-SkipPush` (never push, no prompt), `-SkipPublish`,
`-Message`, `-Python <path>`. Bump `__version__` first; PyPI rejects a version
that already exists.

The token prompt **is** paste-friendly (Ctrl+V / right-click); the characters are
simply not echoed. `publish.ps1` strips stray whitespace, newlines and zero-width
characters from the paste, verifies the `pypi-` prefix and length, and refuses a
TestPyPI token when uploading to PyPI. A 401/403 from PyPI means a truncated
paste, a mismatched scope (the project on PyPI is `humblebundle.py`), or a
revoked token — the script explains this and offers a retry. Set
`$env:HB_PYPI_TOKEN` to skip the prompt.

## Definition of done

- New behaviour has a test that fails without the change.
- `pytest`, `ruff` and `mypy` are clean.
- `README.md` / `llms.txt` / `CHANGELOG.md` updated if the public surface moved.
- `humblebundle schema` output still describes every model field.
