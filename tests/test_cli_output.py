"""Tests for the output formats, quiet mode, colour and exit codes.

These are the parts of the CLI that exist for other programs rather than for a
person reading the screen, so they are tested against the exact bytes written.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

import humblebundle.cli as cli
from humblebundle import Bundle, Money, ProductCollection
from humblebundle.exceptions import (
    AuthenticationError,
    BundleNotFoundError,
    FetchError,
    HumbleBundleError,
    LibraryItemNotFoundError,
    OrderNotFoundError,
    PageDataError,
    StoreProductNotFoundError,
)

BUNDLES = ProductCollection(
    {
        "bundle-b": Bundle(
            key="bundle-b",
            title="Bundle B",
            slug="bundle-bee",
            price=Money(9.99, "USD"),
        ),
        "bundle-a": Bundle(key="bundle-a", title="Bundle A", price=Money(1.0, "USD")),
    }
)


class FakeClient:
    """The smallest client that answers ``bundles list``."""

    def __init__(self, products: ProductCollection = BUNDLES) -> None:
        self.products = products

    def bundles(self, categories: Any = None) -> ProductCollection:
        return self.products


@pytest.fixture(autouse=True)
def fake_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """Install the fake client and reset the module-level output switches."""

    def build(args: Any) -> FakeClient:
        return FakeClient()

    monkeypatch.setattr(cli, "_build_client", build)
    monkeypatch.setattr(cli, "_color", False)
    monkeypatch.setattr(cli, "_quiet", False)


# -- output formats --------------------------------------------------------


def test_the_default_format_is_a_table(capsys: Any) -> None:
    assert cli.main(["bundles", "list"]) == cli.EXIT_OK

    out = capsys.readouterr().out
    assert "KEY" in out.splitlines()[0]
    assert "tip: bundles items bundle-bee" in out


def test_json_is_an_object_keyed_by_record(capsys: Any) -> None:
    assert cli.main(["bundles", "list", "-o", "json"]) == cli.EXIT_OK

    payload = json.loads(capsys.readouterr().out)
    assert payload["bundle-b"]["title"] == "Bundle B"


def test_jsonl_writes_one_object_per_line(capsys: Any) -> None:
    assert cli.main(["bundles", "list", "-o", "jsonl"]) == cli.EXIT_OK

    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2
    assert [json.loads(line)["title"] for line in lines] == ["Bundle B", "Bundle A"]


def test_jsonl_carries_no_page_metadata(capsys: Any) -> None:
    """A line-oriented stream is about the records, not the envelope."""
    assert cli.main(["bundles", "list", "-o", "jsonl", "--fields", "title"]) == cli.EXIT_OK

    for line in capsys.readouterr().out.splitlines():
        assert list(json.loads(line)) == ["title"]


def test_tsv_writes_a_header_and_rows(capsys: Any) -> None:
    assert cli.main(["bundles", "list", "-o", "tsv", "--fields", "key,title"]) == cli.EXIT_OK

    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "key\ttitle"
    assert lines[1] == "bundle-b\tBundle B"


def test_tsv_keeps_empty_values_as_empty_cells(capsys: Any) -> None:
    assert cli.main(["bundles", "list", "-o", "tsv", "--fields", "key,end_date"]) == cli.EXIT_OK

    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "key\tend_date"
    assert lines[1] == "bundle-b\t"


def test_tsv_writes_a_price_as_one_readable_cell(capsys: Any) -> None:
    """A money field is a column, not a JSON blob: ``9.99 USD`` like the table."""
    assert cli.main(["bundles", "list", "-o", "tsv", "--fields", "key,price"]) == cli.EXIT_OK

    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "key\tprice"
    assert lines[1] == "bundle-b\t9.99 USD"


def test_the_format_can_be_given_by_its_long_name(capsys: Any) -> None:
    assert cli.main(["bundles", "list", "--output", "jsonl"]) == cli.EXIT_OK

    assert len(capsys.readouterr().out.splitlines()) == 2


def test_raw_implies_json(capsys: Any) -> None:
    """``--raw`` is a JSON modifier, so it cannot be combined with a table."""
    assert cli.main(["bundles", "list", "--raw"]) == cli.EXIT_OK

    payload = json.loads(capsys.readouterr().out)
    assert payload["bundle-b"]["title"] == "Bundle B"


def test_an_unknown_format_is_a_usage_error(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["bundles", "list", "-o", "yaml"])

    assert excinfo.value.code == cli.EXIT_USAGE


# -- quiet mode ------------------------------------------------------------


def test_quiet_drops_the_count_the_note_and_the_hint(capsys: Any) -> None:
    assert cli.main(["bundles", "list", "-q"]) == cli.EXIT_OK

    out = capsys.readouterr().out
    assert "bundle-b" in out
    assert "products" not in out
    assert "tip:" not in out


def test_quiet_still_prints_every_row(capsys: Any) -> None:
    assert cli.main(["bundles", "list", "--quiet"]) == cli.EXIT_OK

    out = capsys.readouterr().out
    assert "Bundle A" in out
    assert "Bundle B" in out


def test_quiet_does_not_change_json(capsys: Any) -> None:
    assert cli.main(["bundles", "list", "-q", "-o", "json"]) == cli.EXIT_OK

    payload = json.loads(capsys.readouterr().out)
    assert payload["bundle-a"]["title"] == "Bundle A"


# -- colour ----------------------------------------------------------------


def test_colour_is_off_when_stdout_is_not_a_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NO_COLOR", raising=False)
    args = cli.build_parser().parse_args(["wallet", "--color", "auto"])

    cli._configure(args)

    assert cli._color is False


def test_colour_can_be_forced_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NO_COLOR", raising=False)
    args = cli.build_parser().parse_args(["wallet", "--color", "always"])

    cli._configure(args)

    assert cli._color is True


def test_no_color_switches_colour_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NO_COLOR", raising=False)
    args = cli.build_parser().parse_args(["wallet", "--no-color"])

    cli._configure(args)

    assert cli._color is False


def test_the_no_color_variable_wins_over_auto(monkeypatch: pytest.MonkeyPatch) -> None:
    """https://no-color.org: the variable is an instruction, not a hint."""
    monkeypatch.setenv("NO_COLOR", "1")
    args = cli.build_parser().parse_args(["wallet", "--color", "auto"])

    cli._configure(args)

    assert cli._color is False


def test_an_explicit_request_beats_the_no_color_variable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``--color always`` on the command line is the most specific request."""
    monkeypatch.setenv("NO_COLOR", "1")
    args = cli.build_parser().parse_args(["wallet", "--color", "always"])

    cli._configure(args)

    assert cli._color is True


def test_style_is_a_no_op_without_colour(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "_color", False)

    assert cli._style("humblebundle", cli._BOLD) == "humblebundle"


def test_style_wraps_text_when_colour_is_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "_color", True)

    assert cli._style("humblebundle", cli._BOLD) == "\x1b[1mhumblebundle\x1b[0m"


def test_a_coloured_table_writes_escape_codes(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    def forced(args: Any) -> FakeClient:
        return FakeClient()

    monkeypatch.setattr(cli, "_build_client", forced)

    assert cli.main(["bundles", "list", "--color", "always"]) == cli.EXIT_OK

    assert "\x1b[1m" in capsys.readouterr().out


# -- grammar ---------------------------------------------------------------


def test_a_bare_noun_lists_its_verbs(capsys: Any) -> None:
    """``humblebundle library`` is a question, so it prints the answer."""
    assert cli.main(["library"]) == cli.EXIT_OK

    out = capsys.readouterr().out
    assert "list" in out
    assert "download" in out
    assert "usage:" in out.lower()


def test_a_verb_less_noun_is_not_mistaken_for_a_bare_noun(
    monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    """``account`` has one action, so it runs rather than printing help."""
    seen: list[str] = []

    class Client(FakeClient):
        def account(self) -> Any:
            seen.append("account")
            raise HumbleBundleError("no account in this fake")

    monkeypatch.setattr(cli, "_build_client", lambda args: Client())

    assert cli.main(["account"]) == cli.EXIT_ERROR
    assert seen == ["account"]
    capsys.readouterr()


def test_no_noun_prints_the_overview(capsys: Any) -> None:
    assert cli.main([]) == cli.EXIT_OK

    out = capsys.readouterr().out
    assert "commands:" in out
    assert "Run 'humblebundle NOUN'" in out


# -- exit codes ------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (cli._LookupFailure("no such record"), cli.EXIT_NOT_FOUND),
        (BundleNotFoundError("no such bundle"), cli.EXIT_NOT_FOUND),
        (StoreProductNotFoundError("no such product"), cli.EXIT_NOT_FOUND),
        (LibraryItemNotFoundError("not owned"), cli.EXIT_NOT_FOUND),
        (OrderNotFoundError("no such order"), cli.EXIT_NOT_FOUND),
        (AuthenticationError("wrong password"), cli.EXIT_AUTH),
        (FetchError("connection reset"), cli.EXIT_NETWORK),
        (PageDataError("the page changed"), cli.EXIT_ERROR),
        (HumbleBundleError("something else"), cli.EXIT_ERROR),
    ],
)
def test_exit_codes_name_the_kind_of_failure(error: HumbleBundleError, code: int) -> None:
    assert cli._exit_code(error) == code


def test_the_codes_are_the_documented_ones() -> None:
    """Scripts branch on these numbers, so they must not drift."""
    assert (
        cli.EXIT_OK,
        cli.EXIT_ERROR,
        cli.EXIT_USAGE,
        cli.EXIT_AUTH,
        cli.EXIT_NOT_FOUND,
        cli.EXIT_NETWORK,
    ) == (0, 1, 2, 3, 4, 5)


def test_a_failure_is_reported_on_stderr(capsys: Any) -> None:
    cli._report(HumbleBundleError("the site is down"))

    captured = capsys.readouterr()
    assert captured.err == "error: the site is down\n"
    assert captured.out == ""


def test_a_missing_record_exits_four(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    class Client(FakeClient):
        def items(self, bundle_or_slug: Any) -> Any:
            raise BundleNotFoundError("no such bundle")

    monkeypatch.setattr(cli, "_build_client", lambda args: Client())

    assert cli.main(["bundles", "items", "nope"]) == cli.EXIT_NOT_FOUND
    capsys.readouterr()
