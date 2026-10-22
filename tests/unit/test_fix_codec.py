from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from dualquant.fix.codec import SOH, FixFormatError, FixParser, _checksum, decode, encode

# the FIX 4.4 specification's own example checksum rule: byte sum modulo 256 over 8=..SOH..
LOGON = encode(
    "A", [(49, "CLIENT"), (56, "LP"), (34, "1"), (52, "20261022-12:00:00.000"), (98, "0"), (108, "30")]
)


def test_round_trip_and_header_layout() -> None:
    assert LOGON.startswith(b"8=FIX.4.4\x019=") and LOGON.endswith(SOH)
    body = LOGON.split(SOH, 2)[2]
    assert int(LOGON.split(SOH)[1][2:]) == len(body) - len(b"10=000\x01")
    msg = decode(LOGON)
    assert msg.msg_type == "A" and msg.get(108) == "30" and msg.seq == 1 and msg.is_admin


@pytest.mark.parametrize(
    "mutate",
    [
        lambda b: b.replace(b"108=30", b"108=31"),  # checksum no longer matches
        lambda b: b.replace(b"9=", b"9=1", 1),  # wrong body length
        lambda b: b.replace(b"8=FIX.4.4", b"8=FIX.4.2"),
        lambda b: b[:-1],  # trailer cut
        lambda b: b.replace(b"\x0198=0", b"\x0198="),  # empty value
    ],
)
def test_corrupted_messages_are_refused(mutate) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(FixFormatError):
        decode(mutate(LOGON))


def test_encoder_refuses_bad_fields() -> None:
    for fields in ([(58, "a\x01b")], [(58, "")], [(0, "x")], [(58, "a"), (58, "b")], [(10, "000")]):
        with pytest.raises(FixFormatError):
            encode("0", fields)


@given(st.lists(st.integers(min_value=1, max_value=len(LOGON) * 3 - 1), max_size=6))
def test_parser_frames_any_split_of_a_stream(cuts: list[int]) -> None:
    stream = LOGON * 3
    parser, out, last = FixParser(), [], 0
    for cut in sorted(set(cuts)):
        out += list(parser.feed(stream[last:cut]))
        last = cut
    out += list(parser.feed(stream[last:]))
    assert [m.msg_type for m in out] == ["A", "A", "A"]


def test_parser_stops_on_garbage() -> None:
    parser = FixParser()
    with pytest.raises(FixFormatError):
        list(parser.feed(b"HTTP/1.1 200 OK\r\n"))
    parser = FixParser()
    with pytest.raises(FixFormatError):
        list(parser.feed(b"8=FIX.4.4\x019=999999\x01"))  # absurd length


def test_checksum_and_body_length_match_the_published_example() -> None:
    # widely published FIX logon example (FIX 4.2 header, same rules): BodyLength 65, CheckSum 062
    raw = (
        b"8=FIX.4.2\x019=65\x0135=A\x0149=SERVER\x0156=CLIENT\x0134=177"
        b"\x0152=20090107-18:15:16\x0198=0\x01108=30\x01"
    )
    assert _checksum(raw) == "062" and len(raw.split(SOH, 2)[2]) == 65
