"""Tests for the React Server Components reader."""

from __future__ import annotations

import pytest

from humblebundle._rsc import (
    FLIGHT_MARKER,
    extract_flight,
    find_dict,
    parse_flight,
    resolve,
    walk,
)


def test_extract_flight_concatenates_chunks() -> None:
    html = (
        "<html><script>self.__next_f.push([1,\"1:{\\\"a\\\":1}\\n\"])</script>"
        "<script>self.__next_f.push([1,\"2:{\\\"b\\\":2}\\n\"])</script></html>"
    )

    flight = extract_flight(html)

    assert flight == "1:{\"a\":1}\n2:{\"b\":2}\n"


def test_extract_flight_returns_empty_string_without_payload() -> None:
    assert extract_flight("<html><body>nothing here</body></html>") == ""


def test_extract_flight_skips_invalid_chunks() -> None:
    html = (
        f"<script>{FLIGHT_MARKER}not-json</script>"
        '<script>self.__next_f.push([1,"1:1\\n"])</script>'
    )

    assert extract_flight(html) == "1:1\n"


def test_parse_flight_decodes_json_rows() -> None:
    rows = parse_flight('1:{"a":1}\n2:[1,2,3]\n')

    assert rows == {"1": {"a": 1}, "2": [1, 2, 3]}


def test_parse_flight_keeps_invalid_json_as_text() -> None:
    rows = parse_flight("1:not json\n")

    assert rows == {"1": "not json"}


def test_parse_flight_reads_text_rows_with_length_prefix() -> None:
    text = "hello world"
    stream = f"1:T{len(text):x},{text}\n2:42\n"

    rows = parse_flight(stream)

    assert rows == {"1": "hello world", "2": 42}


def test_resolve_follows_row_references() -> None:
    rows = parse_flight('1:{"child":"$2"}\n2:{"title":"x"}\n')

    resolved = resolve(rows)

    assert resolved["1"] == {"child": {"title": "x"}}
    assert resolved["2"] == {"title": "x"}


def test_resolve_follows_reference_paths() -> None:
    rows = parse_flight(
        '1:["$","div",null,{"children":"hi"}]\n2:"$1:props:children"\n'
    )

    assert resolve(rows)["2"] == "hi"


def test_resolve_maps_undefined_sentinel_to_none() -> None:
    rows = parse_flight('1:{"value":"$undefined"}\n')

    assert resolve(rows)["1"] == {"value": None}


def test_resolve_handles_reference_cycles() -> None:
    rows = parse_flight('1:"$2"\n2:"$1"\n')

    resolved = resolve(rows)

    assert resolved["1"] is None
    assert resolved["2"] is None


def test_resolve_leaves_unknown_references_untouched() -> None:
    rows = parse_flight('1:"$L65"\n')

    assert resolve(rows)["1"] == "$L65"


def test_walk_yields_containers_once() -> None:
    shared: dict[str, object] = {"shared": True}
    node = {"a": shared, "b": shared, "c": [shared]}

    containers = list(walk(node))

    assert node in containers
    assert containers.count(shared) == 1
    assert containers.count(node["c"]) == 1


def test_find_dict_returns_highest_scoring_match() -> None:
    rows = {
        "1": {"feedItems": [1]},
        "2": {"feedItems": [1, 2, 3]},
    }

    found = find_dict(
        rows,
        lambda node: isinstance(node.get("feedItems"), list),
        scoring=lambda node: len(node["feedItems"]),
    )

    assert found == {"feedItems": [1, 2, 3]}


def test_find_dict_returns_none_without_match() -> None:
    assert find_dict({"1": {"x": 1}}, lambda node: "feedItems" in node) is None


@pytest.mark.parametrize(
    "stream",
    [
        "",
        "\n\n",
        ":HL[1]\n",
        "garbage without a row id\n",
    ],
)
def test_parse_flight_ignores_non_rows(stream: str) -> None:
    assert parse_flight(stream) == {}
