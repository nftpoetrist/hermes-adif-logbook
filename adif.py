"""Read ADIF logs: .adi text with ``<FIELD:length>data`` and .adx XML, one contact (QSO) at a time."""
from __future__ import annotations

import re
import xml.parsers.expat
from pathlib import Path
from typing import Iterator

MAX_FILE_BYTES = 128 * 1024 * 1024
Qso = dict[str, str]  # field name in upper case -> value


class AdifError(ValueError):
    """The file cannot be read as ADIF."""


_TAG = re.compile(rb"<([^:<>]+)(?::([0-9]{1,9}))?(?::[^:<>]*)?>")
_END = re.compile(rb"<eor>", re.I)
_NEXT = re.compile(rb"\s*(?:<|\Z)")


def _value(data: bytes, start: int, length: int) -> tuple[str, int]:
    """The *length* units of data at *start*, and where they end.

    The specification counts characters and knows only ASCII in .adi files. Programs write other letters
    too, as UTF-8 or Windows-1252, and count characters, UTF-16 units or bytes. The count that leads up to
    the next tag is the one that was meant.
    """
    plain = data[start:start + length]
    if plain.isascii():
        return plain.decode("ascii"), start + len(plain)
    wide = data[start:start + 4 * length]
    try:
        text = wide.decode("utf-8")
    except UnicodeDecodeError as exc:
        if exc.start < len(plain):  # not UTF-8
            return plain.decode("cp1252", "replace"), start + len(plain)
        text = wide[:exc.start].decode("utf-8")
    choices = [text[:length], _utf16(text, length), plain.decode("utf-8", "ignore")]
    for choice in choices:
        end = start + len(choice.encode())
        if _NEXT.match(data, end):
            return choice, end
    return choices[0], start + len(choices[0].encode())


def _utf16(text: str, length: int) -> str:
    return text.encode("utf-16-le")[:2 * length].decode("utf-16-le", "ignore")


def read_adi(data: bytes, header: Qso, damaged: list[int]) -> Iterator[Qso]:
    """The contacts of an .adi file. Fills *header*, and *damaged* with the numbers of contacts cut short."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        data = data.decode("utf-16", "replace").encode()
    fields: Qso = {}
    position = number = 0
    record_end = -1  # where the next <EOR> is; the length of the file when there is none
    broken = False
    while found := _TAG.search(data, position):
        position = found.end()
        name = found.group(1).decode("utf-8", "replace").strip().upper()
        if found.group(2) is None:
            if name == "EOH":
                header.update(fields)
                fields, broken = {}, False
            elif name == "EOR":
                number += 1
                if broken:
                    damaged.append(number)
                if fields:
                    yield fields
                fields, broken = {}, False
            continue
        length = int(found.group(2))
        if record_end < position:
            ahead = _END.search(data, position)
            record_end = ahead.start() if ahead else len(data)
        if position + length > record_end:  # the length is wrong: the value ends at the next tag
            broken = True
            following = _TAG.search(data, position, record_end)
            length = (following.start() if following else record_end) - position
        value, position = _value(data, position, length)
        if value.strip():
            fields.setdefault(name, value.strip())
    if "CALL" in fields:  # the last record of a file that was cut off
        damaged.append(number + 1)
        yield fields


def read_adx(data: bytes, header: Qso) -> Iterator[Qso]:
    """The contacts of an .adx file."""
    parser = xml.parsers.expat.ParserCreate()
    done: list[Qso] = []
    path: list[str] = []
    text: list[str] = []
    fields: Qso = {}
    name = ""

    def start(tag: str, attributes: dict[str, str]) -> None:
        nonlocal name, fields
        tag = tag.upper()
        path.append(tag)
        text.clear()
        if tag in ("RECORD", "HEADER") and len(path) < 4:
            fields = {}
        given = {key.upper(): value.upper() for key, value in attributes.items()}
        name = {"APP": f"APP_{given.get('PROGRAMID', '')}_{given.get('FIELDNAME', '')}",
                "USERDEF": given.get("FIELDNAME", "")}.get(tag, tag)

    def end(tag: str) -> None:
        path.pop()
        if path and path[-1] in ("RECORD", "HEADER"):
            value = "".join(text).strip()
            if value and name:
                fields.setdefault(name, value)
        elif tag.upper() == "RECORD" and fields:
            done.append(fields)
        elif tag.upper() == "HEADER":
            header.update(fields)
        text.clear()

    def doctype(*_: object) -> None:
        raise AdifError("has a DOCTYPE, which ADIF does not allow")

    parser.StartElementHandler, parser.EndElementHandler = start, end
    parser.CharacterDataHandler, parser.StartDoctypeDeclHandler = text.append, doctype
    size = 64 * 1024
    for at in range(0, len(data) + 1, size):
        try:
            parser.Parse(data[at:at + size], at + size > len(data))
        except xml.parsers.expat.ExpatError as exc:
            yield from done
            raise AdifError(f"not readable XML from line {exc.lineno} on") from None
        yield from done
        done.clear()


def read(path: Path, header: Qso, damaged: list[int]) -> Iterator[Qso]:
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            raise AdifError(f"larger than {MAX_FILE_BYTES // 2**20} MB, not read")
        with open(path, "rb") as handle:
            data = handle.read(MAX_FILE_BYTES + 1)
    except OSError as exc:
        raise AdifError(exc.strerror or str(exc)) from None
    if path.suffix.lower() == ".adx":
        yield from read_adx(data, header)
    else:
        yield from read_adi(data, header, damaged)
