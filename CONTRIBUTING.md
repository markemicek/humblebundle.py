# Contributing

Thanks for helping out. This project is a small, focused client; the bar is
"keep it small, keep it typed, keep it tested".

## Setup

```bash
git clone https://github.com/markemicek/humblebundle.py
cd humblebundle.py
python -m pip install -e ".[dev]"
```

## Checks

```bash
python -m pytest                 # hermetic: no network access
python -m pytest --cov=humblebundle --cov-report=term-missing
python -m ruff check .
python -m ruff format --check .
python -m mypy
```

All four must pass before a pull request is merged. CI runs them on Python
3.10–3.13 for Windows, macOS and Linux.

## Adding a field to a model

Models are frozen `dataclass`es with `slots=True` and `kw_only=True`. A field is
visible to users (and to `humblebundle schema`) unless its name starts with `_`.

1. Add the field with a type, a default and `metadata={"doc": "..."}`.
2. Map it in the model's `from_payload` / `from_page` / `from_feed_item`
   constructor.
3. Add it to the table in `llms.txt` and, if user-visible, to `README.md`.
4. Add a test asserting the parsed value and that `to_dict()` stays
   JSON-serialisable.

## Adding a parsed value

Normalise URLs, timestamps and list shapes in `_values.py`. Never let raw page
shapes leak into models — model fields must be plain, predictable types
(`str`, `int`, `float`, `bool`, `datetime`, tuples, or other models).

## Tests

The suite must run offline. Use `tests/conftest.py` helpers:

```python
from conftest import feed_page, make_page


def test_something(source_factory):
    source = source_factory({"games": feed_page({"productKey": "x", "title": "X"})})
    bundles = HumbleBundleClient(source=source).bundles()
    assert bundles["x"].title == "X"
```

When humblebundle.com changes its payload, add a fixture that reproduces the new
shape, make the test fail, then fix `_parser.py`/`models.py`.

## Commit and PR style

* Conventional commits (`feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `chore:`).
* One logical change per PR; update `CHANGELOG.md` under *Unreleased*.
* Describe the user-visible impact, not the file list.

## Behaviour that will not be merged

* Anything that circumvents Humble's authentication, captcha or rate limits.
* Features that scrape personal account data or redistribute keys.
* Dependency additions without a strong reason — `requests` is the only runtime
  dependency by design.

## Release

Maintainers only:

```bash
python build_release.py     # build sdist + wheel with normalized names
pwsh ./publish.ps1          # twine check + upload (token typed into a prompt)
```

Both scripts use the Python interpreter that launches them. Override it with the
`BUILD_PY` environment variable (`publish.ps1` also accepts `-Python <path>` or
`HB_PYTHON`) if the build needs a specific setuptools version.

Bump `humblebundle/__init__.py::__version__` and add a `CHANGELOG.md` entry
first. The version is read from that attribute by `pyproject.toml`.
