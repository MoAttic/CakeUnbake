from __future__ import annotations

import pytest

from cakeunbake.binary import sector
from cakeunbake.binary.sector import SectorError

BLOCK = bytes(range(256)) * 8
FORM1 = bytes((0, 0, 0x08, 0))
FORM2 = bytes((1, 2, 0x20, 4))


def test_address_is_binary_coded_minute_second_frame() -> None:
    assert sector.address(0) == bytes((0x00, 0x02, 0x00))
    assert sector.address(16) == bytes((0x00, 0x02, 0x16))
    assert sector.address(75 * 60 * 12 - 150) == bytes((0x12, 0x00, 0x00))


def test_written_sectors_pass_the_check() -> None:
    made = [
        sector.write_mode1(7, BLOCK),
        sector.write_mode2(7, FORM1, BLOCK),
        sector.write_mode2(7, FORM2, bytes(2324)),
    ]
    for one in made:
        assert len(one) == sector.SECTOR
        assert one.startswith(sector.SYNC)
        sector.check(one, 7)
    assert made[0][16:2064] == BLOCK
    assert made[1][24:2072] == BLOCK


def test_form_2_may_leave_its_code_out() -> None:
    made = sector.write_mode2(3, FORM2, bytes(2324))
    sector.check(made[:-4] + bytes(4), 3)
    with pytest.raises(SectorError, match="check codes"):
        sector.check(made[:-4] + b"abcd", 3)


@pytest.mark.parametrize(
    ("at", "name"), [(0, "sync"), (13, "address"), (20, "subheader copy"), (100, "check codes"), (2100, "check codes")]
)
def test_check_names_the_wrong_field(at: int, name: str) -> None:
    made = bytearray(sector.write_mode2(5, FORM1, BLOCK))
    made[at] ^= 1
    with pytest.raises(SectorError, match=name):
        sector.check(bytes(made), 5)


def test_check_refuses_another_mode_and_size() -> None:
    made = bytearray(sector.write_mode1(0, BLOCK))
    made[15] = 3
    with pytest.raises(SectorError, match="mode 3"):
        sector.check(bytes(made), 0)
    with pytest.raises(SectorError, match="bytes"):
        sector.check(bytes(100), 0)


def test_writers_refuse_wrong_sizes() -> None:
    with pytest.raises(SectorError):
        sector.write_mode1(0, BLOCK[:-1])
    with pytest.raises(SectorError):
        sector.write_mode2(0, FORM1, bytes(2324))
    with pytest.raises(SectorError):
        sector.write_mode2(0, b"abc", BLOCK)


def test_parity_is_restored_from_a_stripped_sector() -> None:
    whole = sector.write_mode2(9, FORM1, BLOCK)
    stripped = bytearray(whole)
    stripped[:12] = bytes(12)
    stripped[0x81C:] = bytes(sector.SECTOR - 0x81C)
    sector.restore_ecc(stripped)
    assert bytes(stripped) == whole


def test_write_image_marks_ends_and_tail() -> None:
    made = list(sector.write_image(BLOCK * 4, mode=2, ends={1}, tail=3))
    assert [one[18] for one in made] == [0x08, 0x89, 0x08, 0x00]
    assert made[3][16:24] == bytes(8)
    for lba, one in enumerate(made):
        sector.check(one, lba)
    plain = list(sector.write_image(BLOCK, mode=1, ends=(), tail=1))
    assert plain == [sector.write_mode1(0, BLOCK)]


def test_write_image_refuses_a_cut_block_and_a_mode() -> None:
    for data, mode in ((BLOCK[:-1], 1), (BLOCK, 3)):
        with pytest.raises(SectorError):
            list(sector.write_image(data, mode=mode, ends=(), tail=1))
