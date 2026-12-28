from datetime import date
from struct import pack
from zlib import compress, crc32

import pytest

from payables.boletos import (
    _DEMO_VENDORS,
    MAX_BYTES,
    canonical,
    demo_boleto,
    encoded_terms,
    extract,
)

pytestmark = pytest.mark.preflight

DIGITS = "00190000330000000000000000000000116700000001999"
FORMATTED = f"{DIGITS[:5]}.{DIGITS[5:10]} {DIGITS[10:40]}-{DIGITS[40:]}"
CODE = FORMATTED.encode()


def test_canonical_preserves_leading_zeros() -> None:
    assert canonical(FORMATTED) == canonical(DIGITS) == DIGITS


@pytest.mark.parametrize(
    ("code", "amount", "dates"),
    [
        (DIGITS, 1999, (date(2002, 5, 4), date(2026, 12, 24))),
        ("00190000330000000000000000000000900000000000000", None, ()),
        (
            "0019000033 12345678903 09876543217 6 10000000000000",
            None,
            (date(2000, 7, 3), date(2025, 2, 22)),
        ),
        (
            "00190000330000000000000000000000899780000001999",
            1999,
            (date(2025, 1, 31), date(2049, 9, 22)),
        ),
        (
            "00190000330000000000000000000000299990000001999",
            1999,
            (date(2025, 2, 21), date(2049, 10, 13)),
        ),
    ],
)
def test_encoded_terms(code: str, amount: int | None, dates: tuple[date, ...]) -> None:
    assert encoded_terms(canonical(code)) == (amount, dates)


@pytest.mark.parametrize(
    ("draw", "settlement", "amount", "due"),
    [
        (0, date(2025, 2, 22), 500, date(2025, 2, 22)),
        (1, date(2026, 12, 28), 3999, date(2027, 1, 3)),
        (2, date(2049, 10, 13), 3998, date(2049, 10, 13)),
    ],
)
def test_demo_terms(monkeypatch, draw, settlement, amount, due) -> None:
    monkeypatch.setattr("payables.boletos.randbelow", lambda n: -draw % n)
    demo = demo_boleto(settlement)
    code = canonical(demo["payment_code"])
    assert code.startswith("0009")
    principal, dates = encoded_terms(code)
    assert principal == amount
    assert dates[-1] == due == date.fromisoformat(demo["due_date"])


@pytest.mark.parametrize("document", [vendor[1] for vendor in _DEMO_VENDORS])
def test_demo_vendor_document(document: str) -> None:
    assert len(document) == 14 and document.isascii() and document.isdigit()
    for i in (12, 13):
        weights = (6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)[-i:]
        total = sum(int(d) * w for d, w in zip(document[:i], weights, strict=True))
        assert int(document[i]) == -total % 11 % 10


def test_demo_distinguishes_receipts_with_identical_terms(monkeypatch) -> None:
    receipts = iter((123456, 654321))
    monkeypatch.setattr(
        "payables.boletos.randbelow", lambda n: next(receipts) if n == 10**25 else 0
    )
    first = demo_boleto(date(2026, 12, 28))
    second = demo_boleto(date(2026, 12, 28))
    assert first["payment_code"] != second["payment_code"]
    assert first["expense_details"] != second["expense_details"]


@pytest.mark.parametrize("settlement", [date(2025, 2, 21), date(2049, 10, 14)])
def test_demo_requires_current_cycle(settlement: date) -> None:
    with pytest.raises(ValueError, match="^INVALID_DUE_DATE$"):
        demo_boleto(settlement)


@pytest.mark.parametrize("position", [9, 20, 31, 32])
def test_rejects_wrong_check_digit(position: int) -> None:
    wrong = str((int(DIGITS[position]) + 1) % 10)
    with pytest.raises(ValueError, match="^INVALID_PAYMENT_CODE$"):
        canonical(DIGITS[:position] + wrong + DIGITS[position + 1 :])


@pytest.mark.parametrize(
    "raw",
    [
        "",
        DIGITS[:-1],
        DIGITS + "00",
        DIGITS + "x",
        DIGITS + "\t",
        DIGITS + "\n",
        DIGITS + "\u00a0",
        "٠" + DIGITS[1:],
        "０" + DIGITS[1:],
        "²" + DIGITS[1:],
        DIGITS[:10] + "/" + DIGITS[10:],
        DIGITS + "1x",
        "0018000034 00000000000 00000000000 7 00000000000000",  # Not BRL
        "0019000033 00000000000 00000000000 1 09990000000000",  # Reserved factor
    ],
)
def test_invalid_code(raw: str) -> None:
    with pytest.raises(ValueError, match="^INVALID_PAYMENT_CODE$"):
        canonical(raw)


@pytest.mark.parametrize(
    ("rail", "raw", "error"),
    [
        ("boleto", FORMATTED + " 0", "UNSUPPORTED_UTILITY_BILL"),
        (
            "boleto",
            "8019000036 00000000000 00000000000 1 00000000000000",
            "UNSUPPORTED_UTILITY_BILL",
        ),
        ("utility_bill", DIGITS, "UNSUPPORTED_UTILITY_BILL"),
        ("pix", "key", "PIX_RAIL_DISABLED"),
        ("other", DIGITS, "INVALID_PAYMENT_CODE"),
        ("", DIGITS, "INVALID_PAYMENT_CODE"),
    ],
)
def test_disabled_and_unknown_rails(rail: str, raw: str, error: str) -> None:
    with pytest.raises(ValueError, match=f"^{error}$"):
        canonical(raw, rail)


def xml(*codes: bytes) -> bytes:
    fields = b"".join(b"<payment_code>" + c + b"</payment_code>" for c in codes)
    return b"<boleto>" + fields + b"</boleto>"


def pdf(*codes: bytes) -> bytes:
    document = b"%PDF-1.4\n" + b"".join(b"%payment_code=" + c + b"\n" for c in codes)
    xref = b"xref\n0 4\n0000000000 65535 f \n"
    for number, obj in enumerate(
        [
            b"/Type /Catalog /Pages 2 0 R",
            b"/Type /Pages /Kids [3 0 R] /Count 1",
            b"/Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] /Resources << >>",
        ],
        1,
    ):
        xref += b"%010d 00000 n \n" % len(document)
        document += b"%d 0 obj\n<< %s >>\nendobj\n" % (number, obj)
    return (
        document
        + xref
        + b"trailer\n<< /Size 4 /Root 1 0 R >>\nstartxref\n"
        + str(len(document)).encode()
        + b"\n%%EOF\n"
    )


def png(*codes: bytes) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return pack(">I", len(data)) + kind + data + pack(">I", crc32(kind + data))

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
        + b"".join(chunk(b"tEXt", b"payment_code\0" + c) for c in codes)
        + chunk(b"IDAT", compress(b"\0\0"))
        + chunk(b"IEND", b"")
    )


def jpg(*codes: bytes) -> bytes:
    def segment(marker: int, data: bytes) -> bytes:
        return pack(">BBH", 255, marker, len(data) + 2) + data

    # One gray pixel: DC difference zero, AC end-of-block, six padding bits.
    table = b"\x01" + bytes(16)
    return (
        b"\xff\xd8"
        + b"".join(segment(0xFE, b"payment_code=" + c) for c in codes)
        + segment(0xDB, b"\0" + b"\x01" * 64)
        + segment(0xC0, bytes([8, 0, 1, 0, 1, 1, 1, 0x11, 0]))
        + segment(0xC4, b"\0" + table + b"\x10" + table)
        + segment(0xDA, bytes([1, 1, 0, 0, 63, 0]))
        + b"\x3f\xff\xd9"
    )


@pytest.mark.parametrize(
    ("extension", "build"),
    [
        (".XmL", xml),
        (".PDF", pdf),
        (".pNg", png),
        (".JPG", jpg),
    ],
)
def test_only_one_explicit_field_in_matching_container(extension, build) -> None:
    assert extract(build(CODE), extension) == FORMATTED
    assert extract(build(CODE + b"0"), extension) == FORMATTED + "0"
    for data in [
        build(),
        build(b""),
        build(CODE, CODE),
        build(CODE, b"other"),
        build(CODE)[:-5],
        build(CODE)[1:],
        build(b"\xff"),
        CODE,
        build(CODE).replace(b"payment_code", b"random_field"),
    ]:
        with pytest.raises(ValueError, match="^EXTRACTION_FAILED$"):
            extract(data, extension)
    for other in [".xml", ".pdf", ".png", ".jpg"]:
        if other != extension.lower():
            with pytest.raises(ValueError, match="^EXTRACTION_FAILED$"):
                extract(build(CODE), other)


@pytest.mark.parametrize(
    ("data", "extension"),
    [
        (b'<!DOCTYPE boleto [<!ENTITY x "123">]>' + xml(b"&x;"), ".xml"),
        (xml(b"&#48;" + CODE), ".xml"),
        (xml(b"<nested>" + CODE + b"</nested>"), ".xml"),
        (png(CODE).replace(CODE, b"1" + CODE[1:]), ".png"),
        (jpg(CODE)[:4] + b"\0\0" + jpg(CODE)[6:], ".jpg"),
        (pdf(CODE).replace(b"xref\n0", b"junk\n0"), ".pdf"),
    ],
)
def test_malformed_metadata(data: bytes, extension: str) -> None:
    with pytest.raises(ValueError, match="^EXTRACTION_FAILED$"):
        extract(data, extension)


def test_pdf_markers_without_objects_or_table() -> None:
    data = (
        b"%PDF-1.4\n%payment_code="
        + DIGITS.encode()
        + b"\nendobj\nxref\ntrailer\nstartxref\n78\n%%EOF"
    )
    with pytest.raises(ValueError, match="^EXTRACTION_FAILED$"):
        extract(data, ".pdf")


@pytest.mark.parametrize(
    ("original", "replacement"),
    [
        (b"1 0 obj", b"2 0 obj"),
        (b"/Catalog", b"/Invalid"),
        (b"xref\n0 4", b"xref\n0 3"),
        (b"xref\n0 4", b"xref\n0 1000000000"),
        (b"65535 f", b"65535 n"),
        (b"65535 f \n000", b"65535 f \n001"),
        (b"00000 n \n000", b"00000 n \n001"),
        (b"/Size 4", b"/Size 3"),
        (b"/Root 1", b"/Root 2"),
        (b"/Root 1", b"/Root 4"),
        (b"startxref\n", b"startxref\n1"),
    ],
)
def test_pdf_inconsistent_structure(original: bytes, replacement: bytes) -> None:
    data = pdf(CODE).replace(original, replacement, 1)
    with pytest.raises(ValueError, match="^EXTRACTION_FAILED$"):
        extract(data, ".pdf")


@pytest.mark.parametrize("extension", ["", "xml", ".jpeg", ".txt", ".xml.exe"])
def test_unsupported_extension(extension: str) -> None:
    with pytest.raises(ValueError, match="^UNSUPPORTED_FILE_TYPE$"):
        extract(xml(CODE), extension)


def test_decimal_ten_megabytes_inclusive() -> None:
    data = xml(CODE).ljust(10_000_000)
    assert len(data) == MAX_BYTES
    assert extract(data, ".xml") == FORMATTED
    with pytest.raises(ValueError, match="^FILE_TOO_LARGE$"):
        extract(data + b" ", ".xml")
