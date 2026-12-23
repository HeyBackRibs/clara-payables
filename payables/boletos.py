"""Boleto identifiers and deterministic test metadata, never OCR or rendering."""

import re
from zlib import crc32

MAX_BYTES = 10_000_000
_FORMATTING = str.maketrans("", "", " .-")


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
    if len(digits) == 48:
        raise ValueError("UNSUPPORTED_UTILITY_BILL")
    if len(digits) != 47:
        raise ValueError("INVALID_PAYMENT_CODE")
    return digits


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


def _pdf(data: bytes) -> bytes:
    # Header comment only: never look inside content streams for a candidate.
    header = re.match(rb"%PDF-1\.[0-7]\r?\n%payment_code=([^\r\n]*)\r?\n", data)
    if not header or data.count(b"%payment_code=") != 1:
        raise ValueError
    start = data.rfind(b"startxref")
    trailer = re.fullmatch(rb"startxref\s+([0-9]{1,10})\s+%%EOF\s*", data[start:])
    if not trailer:
        raise ValueError
    offset = int(trailer[1])
    if not (
        data.startswith(b"xref", offset)
        and data.find(b"endobj", header.end(), offset) >= 0
        and data.find(b"trailer", offset, start) >= 0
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
