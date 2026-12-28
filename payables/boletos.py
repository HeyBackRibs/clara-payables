"""Boleto identifiers and deterministic test metadata, never OCR or rendering."""

import re
from datetime import date, timedelta
from secrets import randbelow
from zlib import crc32

MAX_BYTES = 10_000_000
_FORMATTING = str.maketrans("", "", " .-")
_CYCLE_START = date(2025, 2, 22)
_DEMO_VENDORS = (
    ("Papelaria Ipê Azul Ltda", "99000001000101", "Printer paper"),
    ("Café Serra de Lua Ltda", "99000004000137", "Office coffee"),
    ("Gráfica Ponto Verde Ltda", "99000005000181", "Business cards"),
    ("Nuvem Norte Tecnologia", "99000006000126", "Cloud hosting"),
    ("Via Sul Entregas", "99000007000170", "Local deliveries"),
    ("Estúdio Horizonte", "99000008000115", "Design services"),
    ("Embalagens Jacarandá", "99000009000160", "Shipping supplies"),
    ("Copa & Cozinha", "99000010000194", "Kitchen supplies"),
    ("Jardins do Vale", "99000011000139", "Plant maintenance"),
    ("Oficina Central", "99000012000183", "Equipment repairs"),
)


def _field_digit(field: str) -> int:
    total = 0
    for index, digit in enumerate(reversed(field)):
        product = int(digit) * (2 - index % 2)
        total += product - 9 if product > 9 else product
    return -total % 10


def _general_digit(code: str) -> int:
    # Barcode order, omitting the general digit and all three field digits.
    body = code[:4] + code[33:] + code[4:9] + code[10:20] + code[21:31]
    total = sum(
        int(digit) * (2 + index % 8) for index, digit in enumerate(reversed(body))
    )
    check = 11 - total % 11
    return 1 if check >= 10 else check


def canonical(raw: str, rail: str = "boleto") -> str:
    if rail == "pix":
        raise ValueError("PIX_RAIL_DISABLED")
    if rail == "utility_bill":
        raise ValueError("UNSUPPORTED_UTILITY_BILL")
    if rail != "boleto" or not isinstance(raw, str):
        raise ValueError("INVALID_PAYMENT_CODE")
    digits = raw.translate(_FORMATTING)
    if not digits.isascii() or not digits.isdigit():
        raise ValueError("INVALID_PAYMENT_CODE")
    if len(digits) == 48 or (len(digits) == 47 and digits.startswith("8")):
        raise ValueError("UNSUPPORTED_UTILITY_BILL")
    if (
        len(digits) != 47
        or digits[3] != "9"
        or 0 < int(digits[33:37]) < 1000
        or _field_digit(digits[:9]) != int(digits[9])
        or _field_digit(digits[10:20]) != int(digits[20])
        or _field_digit(digits[21:31]) != int(digits[31])
        or _general_digit(digits) != int(digits[32])
    ):
        raise ValueError("INVALID_PAYMENT_CODE")
    return digits


def encoded_terms(code: str) -> tuple[int | None, tuple[date, ...]]:
    """Return the fixed amount and both possible dates, oldest cycle first."""
    amount = int(code[37:]) or None
    factor = int(code[33:37])
    if not factor:
        return amount, ()
    current = _CYCLE_START + timedelta(days=factor - 1000)
    return amount, (current - timedelta(days=9000), current)


def demo_boleto(first_day: date, *, max_centavos: int = 3999) -> dict[str, str]:
    factor = 1000 + (first_day - _CYCLE_START).days
    if not 1000 <= factor <= 9999:
        raise ValueError("INVALID_DUE_DATE")
    days = randbelow(min(7, 10000 - factor))
    amount = 500 + randbelow(max_centavos - 500 + 1)
    free = f"{randbelow(10**25):025d}"
    fields = ("0009" + free[:5], free[5:15], free[15:])
    prefix = "".join(f"{field}{_field_digit(field)}" for field in fields)
    terms = f"{factor + days:04d}{amount:010d}"
    check = _general_digit(prefix + "0" + terms)
    name, document, expense = _DEMO_VENDORS[randbelow(len(_DEMO_VENDORS))]
    return {
        "payment_code": f"{prefix}{check}{terms}",
        "payee_name": name,
        "payee_document": document,
        "due_date": (first_day + timedelta(days=days)).isoformat(),
        "expense_details": f"{expense} · Receipt #{free[-6:]}",
    }


def _xml(data: bytes) -> bytes:
    # Only the literal test envelope; no XML parser, entities or nested markup.
    match = re.fullmatch(
        rb'(?:<\?xml version="1\.0"(?: encoding="[Uu][Tt][Ff]-8")?\?>)?'
        rb"[ \t\r\n]*<boleto>[ \t\r\n]*<payment_code>([^<&]*)</payment_code>"
        rb"[ \t\r\n]*</boleto>[ \t\r\n]*",
        data,
    )
    if not match or b"]]>" in data:
        raise ValueError
    return match[1]


_PDF_HEADER = re.compile(rb"%PDF-1\.[0-7]\r?\n%payment_code=([^\r\n]+)\r?\n")
_PDF_OBJECT = re.compile(
    rb"([1-9][0-9]{0,2}) 0 obj\r?\n<< (/[^\r\n]{1,4095}) >>\r?\nendobj\r?\n"
)
_PDF_XREF = re.compile(
    rb"xref\r?\n0 ([1-9][0-9]{0,2})\r?\n0000000000 65535 f(?: \n|\r\n)"
)
_PDF_ENTRY = re.compile(rb"([0-9]{10}) 00000 n(?: \n|\r\n)")
_PDF_TRAILER = re.compile(
    rb"trailer\r?\n<< /Size ([1-9][0-9]{0,2}) /Root ([1-9][0-9]{0,2}) 0 R >>\r?\n"
    rb"startxref\r?\n([0-9]{1,10})\r?\n%%EOF\s*"
)


def _pdf(data: bytes) -> bytes:
    # Header comment only: never look inside content streams for a candidate.
    header = _PDF_HEADER.match(data)
    if not header or data.count(b"%payment_code=") != 1:
        raise ValueError
    # One classic table, with objects in number order and no streams or updates.
    offset = data.find(b"\nxref", header.end()) + 1
    table = _PDF_XREF.match(data, offset)
    if not table:
        raise ValueError
    size = int(table[1])
    pos = header.end()
    row = table.end()
    catalog = None
    for number in range(1, size):
        obj = _PDF_OBJECT.match(data, pos, offset)
        entry = _PDF_ENTRY.match(data, row)
        if not obj or int(obj[1]) != number or not entry or int(entry[1]) != pos:
            raise ValueError
        if data.startswith(b"/Type /Catalog ", obj.start(2)):
            if catalog is not None:
                raise ValueError
            catalog = number
        pos = obj.end()
        row = entry.end()
    trailer = _PDF_TRAILER.fullmatch(data, row)
    if (
        pos != offset
        or not trailer
        or int(trailer[1]) != size
        or int(trailer[2]) != catalog
        or int(trailer[3]) != offset
    ):
        raise ValueError
    return header[1]


def _png(data: bytes) -> bytes:
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError
    view = memoryview(data)
    pos = 8
    code = None
    image = False
    while pos + 12 <= len(data):
        size = int.from_bytes(data[pos : pos + 4])
        kind = data[pos + 4 : pos + 8]
        end = pos + 8 + size
        if end + 4 > len(data) or crc32(view[pos + 4 : end]) != int.from_bytes(
            data[end : end + 4]
        ):
            raise ValueError
        if pos == 8:
            if kind != b"IHDR" or size != 13:
                raise ValueError
        elif kind == b"IHDR":
            raise ValueError
        elif kind == b"tEXt" and data.startswith(b"payment_code\0", pos + 8, end):
            if code is not None:
                raise ValueError
            code = data[pos + 8 + len(b"payment_code\0") : end]
        elif kind == b"IDAT" and size:
            image = True
        elif kind == b"IEND":
            if size or end + 4 != len(data) or not image or code is None:
                raise ValueError
            return code
        pos = end + 4
    raise ValueError


def _jpg(data: bytes) -> bytes:
    if not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
        raise ValueError
    pos = 2
    code = None
    frame = False
    while pos + 4 <= len(data):
        marker = data[pos : pos + 2]
        size = int.from_bytes(data[pos + 2 : pos + 4])
        end = pos + 2 + size
        if marker[0] != 0xFF or size < 2 or end > len(data) - 2:
            raise ValueError
        if marker == b"\xff\xfe" and data.startswith(b"payment_code=", pos + 4, end):
            if code is not None:
                raise ValueError
            code = data[pos + 4 + len(b"payment_code=") : end]
        elif marker == b"\xff\xc0":
            if frame or size < 11:
                raise ValueError
            frame = True
        elif marker == b"\xff\xda":
            if not frame or size < 8 or end >= len(data) - 2 or code is None:
                raise ValueError
            # Single scan: only stuffed bytes and restart markers before EOI.
            if _SCAN_MARKER.search(data, end, len(data) - 2):
                raise ValueError
            return code
        pos = end
    raise ValueError


_SCAN_MARKER = re.compile(rb"\xff(?![\x00\xd0-\xd7])")
_READERS = {".pdf": _pdf, ".xml": _xml, ".png": _png, ".jpg": _jpg}
EXTENSIONS = frozenset(_READERS)


def extract(data: bytes, extension: str) -> str:
    if len(data) > MAX_BYTES:
        raise ValueError("FILE_TOO_LARGE")
    reader = _READERS.get(extension.lower())
    if reader is None:
        raise ValueError("UNSUPPORTED_FILE_TYPE")
    try:
        value = reader(data).decode("utf-8")
    except ValueError:
        raise ValueError("EXTRACTION_FAILED") from None
    if not value or value.isspace() or not value.isprintable():
        raise ValueError("EXTRACTION_FAILED")
    return value
