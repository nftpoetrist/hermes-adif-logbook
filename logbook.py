"""What the tools answer: finding contacts, and counting them by band, mode, country and so on."""
from __future__ import annotations

import heapq
import json
import os
import re
import time as clock
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from . import adif
from .adif import AdifError, Qso
from .tables import BANDS, DXCC

SUFFIXES = (".adi", ".adif", ".adx")
MAX_FILES = 200
WALK_BUDGET = 20_000
MAX_CALL_BYTES = 256 * 1024 * 1024  # of all logs one call reads
MAX_SECONDS = 60  # for reading the logs in one call
MAX_GROUPS = 200_000
MAX_VALUE = 1_000  # characters of one field in a result
MAX_RESULT = 120_000  # characters of one answer


class SettingsError(ValueError):
    """The plugin settings are unusable."""


class LookupFailed(ValueError):
    """A log asked for does not exist."""


def configured_paths(value: Any) -> list[Path]:
    if value in (None, ""):
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not all(isinstance(p, str) and p.strip() for p in value):
        raise SettingsError("settings.paths must be a list of ADIF files or folders holding them")
    return [Path(p.strip()).expanduser() for p in value]


def discover(paths: list[Path], problems: list[str]) -> dict[str, Path]:
    """The logs under *paths* by the name the tools use: the file name, numbered when it repeats."""
    found: dict[str, Path] = {}
    seen: set[str] = set()
    for root in paths:
        if root.is_file():
            files: Iterator[Path] = iter([root])
        elif root.is_dir():
            files = _walk(root, problems)
        else:
            problems.append(f"{root}: no such file or folder")
            continue
        for path in files:
            real = os.path.realpath(path)
            if real in seen:
                continue
            seen.add(real)
            if len(found) >= MAX_FILES:
                problems.append(f"only the first {MAX_FILES} files are used")
                return found
            name, number = path.name, 2
            while name in found:
                name, number = f"{path.stem} ({number}){path.suffix}", number + 1
            found[name] = path
    return found


def _walk(root: Path, problems: list[str]) -> Iterator[Path]:
    looked = 0
    for folder, names, files in os.walk(root, onerror=lambda exc: problems.append(str(exc))):
        looked += 1
        if looked > WALK_BUDGET:
            problems.append(f"{root}: stopped looking after {WALK_BUDGET} folders")
            return
        names[:] = sorted(n for n in names if not n.startswith("."))
        for name in sorted(files):
            path = Path(folder, name)
            if name.lower().endswith(SUFFIXES) and not name.startswith(".") and not path.is_symlink():
                yield path


# --- What a contact says ---------------------------------------------------------------------------------

def band(qso: Qso) -> str:
    """The band as written, or the one its frequency lies in."""
    written = qso.get("BAND", "").lower()
    if written and written[0].isdigit() or written == "submm":
        return written
    try:
        frequency = float(qso.get("FREQ", ""))
    except ValueError:
        return ""
    return next((name for name, low, high in BANDS if low <= frequency <= high), "")


def mode(qso: Qso) -> str:
    """FT4 for MODE=MFSK SUBMODE=FT4 as well as for MODE=FT4; USB and LSB are SSB."""
    written = qso.get("MODE", "").upper()
    if written in ("USB", "LSB"):
        return "SSB"
    return written if written == "SSB" else qso.get("SUBMODE", "").upper() or written


def entity(qso: Qso) -> str | None:
    """The DXCC entity by its number."""
    number = qso.get("DXCC", "")
    return DXCC.get(int(number)) if re.fullmatch(r"[0-9]{1,4}", number) else None


# Programs spell these differently from the DXCC list.
_ALIASES = {"USA": 291, "U.S.A.": 291, "UNITED STATES": 291, "GERMANY": 230, "FED. REP. OF GERMANY": 230}


def country(qso: Qso) -> str:
    """The entity by its number, else the name written."""
    written = qso.get("COUNTRY", "").upper()
    return entity(qso) or DXCC.get(_ALIASES.get(written, 0)) or written


def date(qso: Qso) -> str:
    """``2025-09-16``, or nothing when the log has no usable date."""
    written = qso.get("QSO_DATE", "")
    if not re.fullmatch(r"[0-9]{8}", written):
        return ""
    return f"{written[:4]}-{written[4:6]}-{written[6:]}"


def time(qso: Qso) -> str:
    written = qso.get("TIME_ON", "")
    return f"{written[:2]}:{written[2:4]}" if re.fullmatch(r"[0-9]{4}(?:[0-9]{2})?", written) else ""


_CONFIRMED = (("card", "QSL_RCVD"), ("lotw", "LOTW_QSL_RCVD"), ("eqsl", "EQSL_QSL_RCVD"), ("dcl", "DCL_QSL_RCVD"))


def confirmed(qso: Qso) -> list[str]:
    """How the other station confirmed the contact. V (verified) is the old word for credit granted."""
    return [name for name, field in _CONFIRMED if qso.get(field, "")[:1] in ("Y", "y", "V", "v")]


def _grid(qso: Qso) -> str:
    return (qso.get("GRIDSQUARE") or qso.get("VUCC_GRIDS", "").partition(",")[0]).upper()


_REFERENCES = ("POTA_REF", "SOTA_REF", "WWFF_REF", "IOTA")


def _list(qso: Qso, *fields: str) -> list[str]:
    """The entries of comma-delimited fields, each once: ``K-5033,K-10000@US-CA`` -> K-5033, K-10000."""
    parts = (part.partition("@")[0].strip().upper() for field in fields for part in qso.get(field, "").split(","))
    return list(dict.fromkeys(part for part in parts if part))


def _one(read: Callable[[Qso], str]) -> Callable[[Qso], list[str]]:
    return lambda qso: [value] if (value := read(qso)) else []


def _field(name: str) -> Callable[[Qso], list[str]]:
    return _one(lambda qso: qso.get(name, "").upper())


def _state(qso: Qso) -> str:
    # MA is Massachusetts, but also a state elsewhere.
    state = qso.get("STATE", "").upper()
    return f"{state}, {country(qso)}".rstrip(", ") if state else ""


def _zone(name: str) -> Callable[[Qso], list[str]]:
    return _one(lambda qso: qso.get(name, "").lstrip("0"))


GROUPS: dict[str, Callable[[Qso], list[str]]] = {
    "call": _field("CALL"), "band": _one(band), "mode": _one(mode), "country": _one(country),
    "continent": _field("CONT"), "state": _one(_state), "grid": _one(lambda qso: _grid(qso)[:4]),
    "cq_zone": _zone("CQZ"), "itu_zone": _zone("ITUZ"), "year": _one(lambda qso: date(qso)[:4]),
    "month": _one(lambda qso: date(qso)[:7]), "day": _one(date), "park": lambda qso: _list(qso, "POTA_REF"),
    "summit": lambda qso: _list(qso, "SOTA_REF"), "island": lambda qso: _list(qso, "IOTA"),
    "my_park": lambda qso: _list(qso, "MY_POTA_REF"), "my_summit": lambda qso: _list(qso, "MY_SOTA_REF"),
    "contest": _field("CONTEST_ID"), "my_call": _one(lambda qso: (qso.get("STATION_CALLSIGN")
                                                                or qso.get("OPERATOR", "")).upper()),
}
_IN_ORDER = ("year", "month", "day")


# --- Filters ---------------------------------------------------------------------------------------------

def glob(pattern: str, text: str) -> bool:
    """``*`` stands for anything. Each part is looked for once, so this takes one pass."""
    first, *rest = pattern.split("*")
    if not rest:
        return text == pattern
    if not text.startswith(first) or len(text) < len(first) + len(rest[-1]) or not text.endswith(rest[-1]):
        return False
    position, end = len(first), len(text) - len(rest[-1])
    for part in rest[:-1]:
        at = text.find(part, position, end)
        if at < 0:
            return False
        position = at + len(part)
    return True


def matcher(wanted: dict[str, str]) -> Callable[[Qso], bool]:
    """A test for one contact from the filters given."""
    tests: list[Callable[[Qso], bool]] = []
    if call := wanted.get("call", "").upper():
        def is_call(qso: Qso) -> bool:  # K1ABC also finds K1ABC/P and VE3/K1ABC
            written = qso.get("CALL", "").upper()
            return glob(call, written) or any(glob(call, part) for part in written.split("/"))
        tests.append(is_call)
    if name := wanted.get("country", "").upper():
        words = name.split()
        tests.append(lambda qso: name == qso.get("DXCC") if name.isdigit() else
                     all(word in f"{country(qso)} {qso.get('COUNTRY', '').upper()}" for word in words))
    if wanted_band := wanted.get("band", "").lower():
        tests.append(lambda qso: band(qso) == wanted_band)
    if wanted_mode := wanted.get("mode", "").upper():
        tests.append(lambda qso: wanted_mode in (mode(qso), qso.get("MODE", "").upper(), qso.get("SUBMODE", "").upper()))
    if first := wanted.get("date_from"):
        tests.append(lambda qso: date(qso) >= first)  # 2025 < 2025-01-01, so a year or month works as it is
    if last := wanted.get("date_to"):
        tests.append(lambda qso: "" < date(qso)[:len(last)] <= last)
    if state := wanted.get("state", "").upper():
        tests.append(lambda qso: qso.get("STATE", "").upper() == state)
    if grid := wanted.get("grid", "").upper():
        tests.append(lambda qso: any(g.strip().upper().startswith(grid) for g in
                                     [qso.get("GRIDSQUARE", ""), *qso.get("VUCC_GRIDS", "").split(",")]))
    if reference := wanted.get("reference", "").upper():
        fields = (*_REFERENCES, *(f"MY_{field}" for field in _REFERENCES), "SIG_INFO", "MY_SIG_INFO")
        tests.append(lambda qso: reference in _list(qso, *fields))
    if text := wanted.get("text", "").casefold():
        tests.append(lambda qso: any(text in value.casefold() for value in qso.values()))
    if how := wanted.get("confirmed"):
        tests.append({"any": lambda qso: bool(confirmed(qso)), "none": lambda qso: not confirmed(qso)}.get(
            how, lambda qso: how in confirmed(qso)))
    return lambda qso: all(test(qso) for test in tests)


# --- The tools -------------------------------------------------------------------------------------------

class Logbook:
    """The configured logs for one call."""

    def __init__(self, paths: list[Path], wanted: str | None):
        self.problems: list[str] = []
        self.logs: list[dict[str, Any]] = []
        self.files = discover(paths, self.problems)
        if wanted is not None:
            if wanted not in self.files:
                raise LookupFailed(f"no configured log is named {wanted!r}; the logs are: "
                                   + (", ".join(list(self.files)[:20]) or "none"))
            self.files = {wanted: self.files[wanted]}

    def contacts(self) -> Iterator[tuple[str, Qso]]:
        left = MAX_CALL_BYTES
        end = clock.monotonic() + MAX_SECONDS
        for name, path in self.files.items():
            try:
                left -= path.stat().st_size
            except OSError:
                pass  # read() reports it
            if left < 0:
                self.problems.append(f"{name} and the logs after it were not read: more than "
                                     f"{MAX_CALL_BYTES // 2**20} MB in all; pass log")
                return
            header: Qso = {}
            damaged: list[int] = []
            count = 0
            try:
                for qso in adif.read(path, header, damaged):
                    count += 1
                    yield name, qso
                    if not count % 1000 and clock.monotonic() > end:
                        self.problems.append(f"stopped reading after {MAX_SECONDS} seconds, at contact {count} of {name}")
                        return
            except AdifError as exc:
                self.problems.append(f"{name}: {exc}")
            if not count and not header:
                self.problems.append(f"{name}: no ADIF contacts in it")
                continue
            self.logs.append({"log": name, "contacts": count,
                              **({"program": header["PROGRAMID"][:100]} if "PROGRAMID" in header else {})})
            if damaged:
                self.problems.append(f"{name}: {len(damaged)} damaged contacts (a field length that does not fit, or "
                                     f"a file that was cut off), the first is number {damaged[0]}")

    def finish(self, out: dict[str, Any]) -> dict[str, Any]:
        out = {"logs": self.logs, **out}
        if self.problems:
            out["problems"] = self.problems[:50]
        for most in (100, 50, 20, 10, 5, 2):
            if len(json.dumps(out, ensure_ascii=False)) <= MAX_RESULT:
                break
            out = _shorten(out, most)
            out["shortened"] = f"too long: only the first {most} entries of each list or contact, and long texts are cut"
        return out


def _shorten(value: Any, most: int) -> Any:
    if isinstance(value, dict):
        return {key: _shorten(item, most) for key, item in list(value.items())[:most]}
    if isinstance(value, list):
        return [_shorten(item, most) for item in value[:most]]
    return value[:most * 10] + "…" if isinstance(value, str) and len(value) > most * 10 else value


def _cut(text: str) -> str:
    return text if len(text) <= MAX_VALUE else text[:MAX_VALUE] + "…"


_SHOWN = (("freq_mhz", "FREQ"), ("rst_sent", "RST_SENT"), ("rst_rcvd", "RST_RCVD"), ("state", "STATE"),
          ("name", "NAME_INTL", "NAME"), ("qth", "QTH_INTL", "QTH"), ("comment", "COMMENT_INTL", "COMMENT"))


def _row(name: str, qso: Qso, details: bool) -> dict[str, Any]:
    row: dict[str, Any] = {"log": name, "call": qso.get("CALL", "").upper(),
                           "utc": " ".join(x for x in (date(qso), time(qso)) if x),
                           "band": band(qso), "mode": mode(qso), "country": country(qso)}
    if details:
        row["fields"] = {key[:100]: _cut(value) for key, value in qso.items()}
    else:
        for key, *fields in _SHOWN:
            row[key] = next((qso[field] for field in fields if field in qso), "")
        row["grid"] = _grid(qso)
        row["references"] = _list(qso, *_REFERENCES)
        row["my_references"] = _list(qso, *(f"MY_{field}" for field in _REFERENCES))
    row["confirmed_by"] = confirmed(qso)
    return {key: _cut(value) if isinstance(value, str) else value for key, value in row.items()
            if value or key == "confirmed_by"}


def search(book: Logbook, wanted: dict[str, str], details: bool, limit: int, offset: int) -> dict[str, Any]:
    matches = matcher(wanted)
    total = 0

    def found() -> Iterator[tuple[str, str, int, str, Qso]]:
        nonlocal total
        for name, qso in book.contacts():
            if matches(qso):
                total += 1
                yield date(qso), qso.get("TIME_ON", ""), -total, name, qso
    newest = heapq.nlargest(offset + limit, found(), key=lambda row: row[:3])
    out: dict[str, Any] = {"total": total, "contacts": [_row(row[3], row[4], details) for row in newest[offset:]]}
    if total > offset + limit:
        out["next_offset"] = offset + limit
    return book.finish(out)


def stats(book: Logbook, wanted: dict[str, str], by: str, then_by: str | None, limit: int,
          offset: int) -> dict[str, Any]:
    matches = matcher(wanted)
    kinds = [by, *([then_by] if then_by else [])]
    groups: dict[tuple[str, ...], dict[str, Any]] = {}
    seen: set[tuple[str, ...]] = set()
    total = without = unnumbered = repeats = sure = left_out = 0
    first = last = ""
    for _, qso in book.contacts():
        if not matches(qso):
            continue
        total += 1
        day = date(qso)
        if day:
            first, last = min(first or day, day), max(last, day)
        key = (qso.get("CALL", "").upper(), day, time(qso), band(qso), mode(qso))
        repeats += key in seen
        seen.add(key)
        unnumbered += entity(qso) is None
        how = confirmed(qso)
        sure += bool(how)
        keys: list[tuple[str, ...]] = [()]
        for kind in kinds:
            keys = [(*start, _cut(value)) for start in keys for value in GROUPS[kind](qso)[:20]]
        if not keys:
            without += 1
        for group in keys:
            if group not in groups and len(groups) >= MAX_GROUPS:
                left_out += 1
                continue
            row = groups.setdefault(group, {"contacts": 0, "confirmed": 0})
            row["contacts"] += 1
            row["confirmed"] += bool(how)
            for name in how:
                row[name] = row.get(name, 0) + 1
    if by in _IN_ORDER:
        order = sorted(groups)
    else:
        order = sorted(groups, key=lambda group: (-groups[group]["contacts"], group))
    out: dict[str, Any] = {"contacts": total, "confirmed": sure}
    if first:
        out["first_day"], out["last_day"] = first, last
    if repeats:
        out["repeated_contacts"] = repeats
    if without:
        out["not_in_a_group"] = without
    if unnumbered and "country" in kinds:
        out["without_dxcc_number"] = unnumbered
    if left_out:
        book.problems.append(f"more than {MAX_GROUPS} groups; the groups after that are not counted")
    out["groups_total"] = len(groups)
    out["groups_confirmed"] = sum(1 for row in groups.values() if row["confirmed"])
    out["groups"] = [{**dict(zip(kinds, group)), **groups[group]} for group in order[offset:offset + limit]]
    if len(order) > offset + limit:
        out["next_offset"] = offset + limit
    return book.finish(out)
