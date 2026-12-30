import random

import pytest

from cakeunbake.codecs import rnc


def _mixed(size: int, seed: int) -> bytes:
    """Bytes with literals, repeats near and far, and long runs."""
    rng = random.Random(seed)
    out = bytearray()
    while len(out) < size:
        kind = rng.randrange(4)
        if kind == 0:
            out += bytes(rng.randrange(256) for _ in range(rng.randrange(1, 90)))
        elif kind == 1:
            out += bytes([rng.randrange(4)]) * rng.randrange(2, 600)
        elif kind == 2 and out:
            start = rng.randrange(len(out))
            out += out[start : start + rng.randrange(2, 300)]
        else:
            out += bytes(rng.randrange(3) for _ in range(rng.randrange(1, 60)))
    return bytes(out[:size])


def test_method_2_writes_the_expected_stream_for_a_run() -> None:
    block = rnc.pack(b"A" * 32, method=2, window=0x1000)
    assert block[rnc.HEADER.size :] == bytes.fromhex("1e411700f000")
    assert rnc.unpack(block) == b"A" * 32


@pytest.mark.parametrize("method", [1, 2])
@pytest.mark.parametrize("size", [19, 300, 0x3000, 0x3001])
def test_packed_bytes_unpack_to_the_input(method: int, size: int) -> None:
    data = _mixed(size, size)
    block = rnc.pack(data, method=method, window=rnc.WINDOW[method])
    assert rnc.unpack(block) == data
    assert block[17] >= (size + 0x2FFF) // 0x3000


@pytest.mark.parametrize("method", [1, 2])
def test_a_long_input_unpacks_from_many_chunks(method: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rnc, "CHUNK", 0x400)
    data = _mixed(5000, 40000)
    block = rnc.pack(data, method=method, window=rnc.WINDOW[method])
    assert rnc.unpack(block) == data
    assert block[17] >= 4


@pytest.mark.parametrize("method", [1, 2])
@pytest.mark.parametrize("size", [1, 2, 3, 8, 17, 18])
def test_blocks_no_longer_than_the_header_pack_and_unpack(method: int, size: int) -> None:
    for data in (bytes(size), bytes(range(size))):
        assert rnc.unpack(rnc.pack(data, method=method, window=rnc.WINDOW[method])) == data


def test_an_8_byte_block_writes_the_expected_stream() -> None:
    block = rnc.pack(bytes(8), method=1, window=0x8000)
    assert block[:12] == b"RNC\x01" + bytes([0, 0, 0, 8]) + len(block[rnc.HEADER.size :]).to_bytes(4, "big")
    assert rnc.unpack(block) == bytes(8)


@pytest.mark.parametrize("method", [1, 2])
def test_packer_refuses_no_bytes(method: int) -> None:
    with pytest.raises(rnc.RncError, match="no bytes"):
        rnc.pack(b"", method=method, window=rnc.WINDOW[method])


@pytest.mark.parametrize("method", [1, 2])
def test_a_narrow_window_still_unpacks(method: int) -> None:
    data = _mixed(5000, 7)
    assert rnc.unpack(rnc.pack(data, method=method, window=0x400)) == data


@pytest.mark.parametrize(("method", "window"), [(3, 0x1000), (1, 0x9000), (2, 0x2000), (2, 0x200)])
def test_packer_refuses_a_method_or_window_it_does_not_have(method: int, window: int) -> None:
    with pytest.raises(rnc.RncError):
        rnc.pack(bytes(64), method=method, window=window)


def test_unpack_refuses_a_damaged_stream() -> None:
    block = bytearray(rnc.pack(_mixed(500, 1), method=1, window=0x8000))
    block[-1] ^= 1
    with pytest.raises(rnc.RncError):
        rnc.unpack(bytes(block))
