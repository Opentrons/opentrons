"""Smartscan timing and frame handling."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from opentrons.drivers.barcode_scanner import smartscan_driver as driver

REPLY = bytes.fromhex("05 d1 00 00 06 ff 24")


@pytest.fixture
def scanner() -> driver.SmartScanner:
    """Create a scanner with a mock serial port."""
    conn = MagicMock()
    conn.read_until = AsyncMock()
    conn.write = AsyncMock()
    result = driver.SmartScanner(conn, "fake")
    result._scan_terminator = b"\r\n"
    return result


async def test_only_response(
    scanner: driver.SmartScanner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A control frame alone at the four-second deadline should end this poll."""
    read = AsyncMock(side_effect=[REPLY])
    monkeypatch.setattr(scanner._conn, "read_until", read)
    monkeypatch.setattr(driver, "monotonic", MagicMock(side_effect=[0, 0, 0, 4.01]))
    assert await scanner.scan_barcode() is None
    read.assert_awaited_once()


@pytest.mark.parametrize(
    "chunks", [[REPLY + b"abc\r\n"], [REPLY[:2], REPLY[2:] + b"ab", b"c\r\n"]]
)
async def test_response_and_barcode(
    scanner: driver.SmartScanner, monkeypatch: pytest.MonkeyPatch, chunks: list[bytes]
) -> None:
    """Keep text adjacent to a reply or split across multiple reads."""
    monkeypatch.setattr(scanner._conn, "read_until", AsyncMock(side_effect=chunks))
    assert await scanner.scan_barcode() == "abc"


async def test_buffered_barcode(scanner: driver.SmartScanner) -> None:
    """Do not trigger a new scan when a complete result is buffered."""
    scanner._receive_buffer = REPLY + b"abc\r\n"
    assert await scanner.scan_barcode() == "abc"
    assert not getattr(scanner._conn.write, "called")
