"""Tests on logs written here, whose numbers are counted by hand, and on what logging programs get wrong.

Set ``ADIF_LOGBOOK_REAL`` to ADIF files or folders (separated by the OS path separator) to also read real
logs and compare them with the ``adif-io`` package.
"""
import hashlib
import importlib
import json
import os
import socket
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def qso(**fields):
    return "".join(f"<{k}:{len(v)}>{v} " for k, v in fields.items()) + "<EOR>\n"


MAIN = "My log\n<ADIF_VER:5>3.1.4 <PROGRAMID:7>MonoLog\n<EOH>\n" + "".join([
    qso(CALL="K1ABC", QSO_DATE="20240310", TIME_ON="120000", BAND="20M", MODE="SSB", SUBMODE="USB", DXCC="291",
        STATE="MA", GRIDSQUARE="FN42aa", QSL_RCVD="Y", NAME="Ann", CQZ="05"),
    qso(CALL="k1abc/p", QSO_DATE="20250916", TIME_ON="2143", FREQ="14.074", MODE="MFSK", SUBMODE="FT4",
        COUNTRY="USA", STATE="MA", LOTW_QSL_RCVD="Y", EQSL_QSL_RCVD="v", POTA_REF="US-5033,US-10000@US-CA"),
    qso(CALL="DL1XYZ", QSO_DATE="20250917", TIME_ON="0001", BAND="40m", MODE="CW", DXCC="230", COUNTRY="Germany",
        MY_POTA_REF="US-0001", COMMENT="first one", RST_SENT="599", RST_RCVD="579", FREQ="7.03"),
    qso(CALL="VE3/K1ABC", QSO_DATE="20251231", TIME_ON="235959", BAND="40M", MODE="FT4", DXCC="1", CQZ="5",
        STATION_CALLSIGN="n0call"),
    qso(CALL="ZZ9", BAND="???", FREQ="0", MODE="LSB", DXCC="0", COUNTRY="Atlantis"),
])


@pytest.fixture(scope="module")
def plugin():
    sys.path.insert(0, str(ROOT.parent))
    try:
        return importlib.import_module(ROOT.name)
    finally:
        sys.path.remove(str(ROOT.parent))


@pytest.fixture(scope="module")
def adif(plugin):
    return sys.modules[f"{ROOT.name}.adif"]


@pytest.fixture(scope="module")
def logbook(plugin):
    return sys.modules[f"{ROOT.name}.logbook"]


class _Ctx:
    """The slice of Hermes's PluginContext this plugin uses."""

    def __init__(self, settings):
        self.settings, self.tools = settings, {}

    def get_config(self, key, default=None):
        return self.settings.get(key, default)

    def register_tool(self, **kw):
        self.tools[kw["name"]] = kw


def _tools(plugin, *paths):
    ctx = _Ctx({"paths": [str(p) for p in paths]})
    plugin.register(ctx)
    return {name: (lambda handler: lambda **args: json.loads(handler(args)))(kw["handler"])
            for name, kw in ctx.tools.items()}


def _write(path: Path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text if isinstance(text, bytes) else text.encode())
    return path


@pytest.fixture
def tools(plugin, tmp_path):
    return _tools(plugin, _write(tmp_path / "logs/main.adi", MAIN).parent)


def _fields(adif, data, damaged=None):
    return list(adif.read_adi(data if isinstance(data, bytes) else data.encode(), {}, [] if damaged is None else damaged))


def test_registers_the_declared_tools_only_while_configured(plugin):
    ctx = _Ctx({})
    plugin.register(ctx)
    declared = (ROOT / "plugin.yaml").read_text(encoding="utf-8")
    assert list(ctx.tools) == ["qso_search", "qso_stats"]
    assert all(f"  - {name}\n" in declared for name in ctx.tools)
    assert not any(kw["check_fn"]() for kw in ctx.tools.values())
    ctx.settings["paths"] = "/somewhere"
    assert all(kw["check_fn"]() for kw in ctx.tools.values())
    ctx.settings["paths"] = [""]
    assert not any(kw["check_fn"]() for kw in ctx.tools.values())
    assert "error" in json.loads(ctx.tools["qso_search"]["handler"]({}))


def test_newest_contacts_first(tools):
    out = tools["qso_search"](limit=3)
    assert out["logs"] == [{"log": "main.adi", "contacts": 5, "program": "MonoLog"}]
    assert (out["total"], out["next_offset"]) == (5, 3)
    assert out["contacts"][1] == {
        "log": "main.adi", "call": "DL1XYZ", "utc": "2025-09-17 00:01", "band": "40m", "mode": "CW",
        "country": "FEDERAL REPUBLIC OF GERMANY", "freq_mhz": "7.03", "rst_sent": "599", "rst_rcvd": "579",
        "comment": "first one", "my_references": ["US-0001"], "confirmed_by": []}
    assert out["contacts"][2] == {
        "log": "main.adi", "call": "K1ABC/P", "utc": "2025-09-16 21:43", "band": "20m", "mode": "FT4",
        "country": "UNITED STATES OF AMERICA", "freq_mhz": "14.074", "state": "MA",
        "references": ["US-5033", "US-10000"], "confirmed_by": ["lotw", "eqsl"]}
    rest = tools["qso_search"](limit=3, offset=3)
    assert [c["call"] for c in rest["contacts"]] == ["K1ABC", "ZZ9"] and "next_offset" not in rest
    assert rest["contacts"][1] == {"log": "main.adi", "call": "ZZ9", "mode": "SSB", "country": "ATLANTIS",
                                   "freq_mhz": "0", "confirmed_by": []}
    full = tools["qso_search"](call="dl1xyz", details=True)["contacts"][0]
    assert full["fields"]["COUNTRY"] == "Germany" and full["fields"]["MY_POTA_REF"] == "US-0001"


@pytest.mark.parametrize("filters, calls", [
    ({"call": "k1abc"}, ["VE3/K1ABC", "K1ABC/P", "K1ABC"]), ({"call": "K1ABC/P"}, ["K1ABC/P"]),
    ({"call": "DL*"}, ["DL1XYZ"]), ({"call": "*1*C"}, ["VE3/K1ABC", "K1ABC/P", "K1ABC"]), ({"call": "K1AB"}, []),
    ({"country": "united america"}, ["K1ABC/P", "K1ABC"]), ({"country": "germany"}, ["DL1XYZ"]),
    ({"country": "291"}, ["K1ABC"]), ({"country": "usa"}, ["K1ABC/P"]), ({"band": "20M"}, ["K1ABC/P", "K1ABC"]),
    ({"mode": "ft4"}, ["VE3/K1ABC", "K1ABC/P"]), ({"mode": "MFSK"}, ["K1ABC/P"]), ({"mode": "ssb"}, ["K1ABC", "ZZ9"]),
    ({"date_from": "2025"}, ["VE3/K1ABC", "DL1XYZ", "K1ABC/P"]), ({"date_from": "2025-09-17"}, ["VE3/K1ABC", "DL1XYZ"]),
    ({"date_to": "2024"}, ["K1ABC"]), ({"date_to": "2025-09"}, ["DL1XYZ", "K1ABC/P", "K1ABC"]),
    ({"date_from": "2025-09-16", "date_to": "2025-09-16"}, ["K1ABC/P"]), ({"state": "ma"}, ["K1ABC/P", "K1ABC"]),
    ({"grid": "fn42"}, ["K1ABC"]), ({"reference": "us-10000"}, ["K1ABC/P"]), ({"reference": "US-0001"}, ["DL1XYZ"]),
    ({"text": "FIRST"}, ["DL1XYZ"]), ({"confirmed": "any"}, ["K1ABC/P", "K1ABC"]), ({"confirmed": "card"}, ["K1ABC"]),
    ({"confirmed": "eqsl"}, ["K1ABC/P"]), ({"confirmed": "none"}, ["VE3/K1ABC", "DL1XYZ", "ZZ9"]),
    ({"confirmed": "any", "band": "20m", "mode": "SSB"}, ["K1ABC"]), ({"log": "main.adi", "call": "ZZ9"}, ["ZZ9"]),
])
def test_filters(tools, filters, calls):
    out = tools["qso_search"](**filters)
    assert [c["call"] for c in out["contacts"]] == calls and out["total"] == len(calls)


def test_counting(tools):
    out = tools["qso_stats"](by="country")
    del out["logs"]
    assert out == {
        "contacts": 5, "confirmed": 2, "first_day": "2024-03-10", "last_day": "2025-12-31", "without_dxcc_number": 2,
        "groups_total": 4, "groups_confirmed": 1, "groups": [
            {"country": "UNITED STATES OF AMERICA", "contacts": 2, "confirmed": 2, "card": 1, "lotw": 1, "eqsl": 1},
            {"country": "ATLANTIS", "contacts": 1, "confirmed": 0}, {"country": "CANADA", "contacts": 1, "confirmed": 0},
            {"country": "FEDERAL REPUBLIC OF GERMANY", "contacts": 1, "confirmed": 0}]}
    out = tools["qso_stats"](by="band", then_by="mode")
    assert out["not_in_a_group"] == 1 and "without_dxcc_number" not in out
    assert [(g["band"], g["mode"], g["contacts"]) for g in out["groups"]] == [
        ("20m", "FT4", 1), ("20m", "SSB", 1), ("40m", "CW", 1), ("40m", "FT4", 1)]
    page = tools["qso_stats"](by="band", then_by="mode", limit=3, offset=1)
    assert len(page["groups"]) == 3 and "next_offset" not in page and page["groups_total"] == 4
    assert tools["qso_stats"](by="band", limit=1)["next_offset"] == 1


@pytest.mark.parametrize("by, groups", [
    ("year", [("2024", 1), ("2025", 3)]), ("month", [("2024-03", 1), ("2025-09", 2), ("2025-12", 1)]),
    ("cq_zone", [("5", 2)]), ("state", [("MA, UNITED STATES OF AMERICA", 2)]), ("grid", [("FN42", 1)]),
    ("park", [("US-10000", 1), ("US-5033", 1)]), ("my_park", [("US-0001", 1)]), ("my_call", [("N0CALL", 1)]),
    ("summit", []), ("contest", []),
])
def test_groups(tools, by, groups):
    assert [(g[by], g["contacts"]) for g in tools["qso_stats"](by=by)["groups"]] == groups


def test_a_contact_in_two_logs_is_reported(plugin, tmp_path):
    again = qso(CALL="k1abc", QSO_DATE="20240310", TIME_ON="1200", FREQ="14.2", MODE="USB")
    tools = _tools(plugin, _write(tmp_path / "a.adi", MAIN), _write(tmp_path / "b.adif", again))
    out = tools["qso_stats"](by="mode")
    assert (out["contacts"], out["repeated_contacts"]) == (6, 1)
    assert "repeated_contacts" not in tools["qso_stats"](by="mode", log="a.adi")


@pytest.mark.parametrize("data, name", [
    ("<NAME:4>café<EOR>".encode(), "café"), ("<NAME:5>café<EOR>".encode(), "café"),
    ("<NAME:4>café\r\n<EOR>".encode("cp1252"), "café"), ("<NAME:2>👍<CALL:1>A<EOR>".encode(), "👍"),
    ("<NAME:4>👍 <CALL:1>A<EOR>".encode(), "👍"), ("<NAME:1>👍 <CALL:1>A<EOR>".encode(), "👍"),
    ("<NAME:5>éa<bé<EOR>".encode(), "éa<bé"), ("<NAME:3>é<é<EOR>".encode(), "é<é"),
    ("<NAME:3>ééjunk<EOR>".encode(), "ééj"), ("<name:3:S>Tom<eor>", "Tom"), ("<Name:03>Tom<Eor>", "Tom"),
    ("<NAME:3>Thomas<EOR>", "Tho"), ("<NAME:6> a\r\nb <EOR>", "a\r\nb"), ("<NAME:9>\x81é Müller".encode("latin-1"), None),
])
def test_lengths_and_encodings(adif, data, name):
    found = _fields(adif, data)
    assert (found[0].get("NAME") if found else None) == name


def test_both_encodings_in_one_file(adif):
    data = "<NAME:5>é é é<EOR>".encode() + "<NAME:5>é é é<EOR>".encode("latin-1")
    assert [f["NAME"] for f in _fields(adif, data)] == ["é é é", "é é é"]


def test_headers_and_loose_text(adif):
    header = {}
    data = b"\xef\xbb\xbf<ADIF_VER:5>3.1.4<eoh>junk <CALL:2>A1 junk > < <EMPTY:0><eor><eor><CALL:2>B2<CALL:2>C3<EOR>"
    assert list(adif.read_adi(data, header, [])) == [{"CALL": "A1"}, {"CALL": "B2"}]
    assert header == {"ADIF_VER": "3.1.4"}
    assert _fields(adif, "<CALL:2>A1<EOR>".encode("utf-16")) == [{"CALL": "A1"}]


def test_damaged_contacts_are_reported(plugin, adif, tmp_path):
    damaged = []
    data = "<CALL:2>A1<EOR><CALL:2>B2<NOTE:30>short<EOR><CALL:2>C3<EOR><CALL:2>D4<NAME:99>cut"
    assert [f["CALL"] for f in _fields(adif, data, damaged)] == ["A1", "B2", "C3", "D4"] and damaged == [2, 4]
    assert _fields(adif, "<NOTE:40>short<CALL:2>B2<EOR><CALL:2>C3<EOR>") == [{"NOTE": "short", "CALL": "B2"}, {"CALL": "C3"}]
    out = _tools(plugin, _write(tmp_path / "x.adi", data))["qso_search"]()
    assert "x.adi: 2 damaged contacts" in out["problems"][0] and out["problems"][0].endswith("number 2")


ADX = """<?xml version="1.0" encoding="UTF-8"?>
<ADX><HEADER><!--x--><PROGRAMID>monolog</PROGRAMID><USERDEF FIELDID="1" TYPE="N">EPC</USERDEF></HEADER><RECORDS>
<RECORD><QSO_DATE>19900620</QSO_DATE><TIME_ON>1523</TIME_ON><CALL>VK9NS</CALL><BAND>20M</BAND><MODE>RTTY</MODE>
<NAME>Jim &amp; Jo</NAME><NAME_INTL>Жим</NAME_INTL><USERDEF FIELDNAME="EPC">32123</USERDEF>
<APP PROGRAMID="MONOLOG" FIELDNAME="Compression" TYPE="s">off</APP></RECORD>
<RECORD><CALL>ON4UN</CALL></RECORD></RECORDS></ADX>"""


def test_adx(plugin, tmp_path):
    tools = _tools(plugin, _write(tmp_path / "x.adx", ADX))
    out = tools["qso_search"]()
    assert out["logs"] == [{"log": "x.adx", "contacts": 2, "program": "monolog"}]
    assert out["contacts"][0]["name"] == "Жим"
    fields = tools["qso_search"](call="VK9NS", details=True)["contacts"][0]["fields"]
    assert (fields["EPC"], fields["APP_MONOLOG_COMPRESSION"], fields["NAME"]) == ("32123", "off", "Jim & Jo")


def test_bad_adx(plugin, tmp_path):
    bomb = '<!DOCTYPE a [<!ENTITY b "cc"><!ENTITY d "&b;&b;">]>' + ADX.split("?>")[1].replace("Jim", "&d;")
    assert "DOCTYPE" in _tools(plugin, _write(tmp_path / "b.adx", bomb))["qso_search"]()["problems"][0]
    assert "DOCTYPE" in _tools(plugin, _write(tmp_path / "c.adx", bomb.encode("utf-16")))["qso_search"]()["problems"][0]
    cut = _tools(plugin, _write(tmp_path / "d.adx", ADX[:-40]))["qso_search"]()
    assert cut["total"] == 1 and "not readable XML" in cut["problems"][0]


@pytest.mark.parametrize("fields, band", [
    ({"BAND": "70CM"}, "70cm"), ({"FREQ": "7.0"}, "40m"), ({"FREQ": "7.35"}, ""), ({"FREQ": "nan"}, ""),
    ({"BAND": "submm"}, "submm"), ({"BAND": "???", "FREQ": "144.3"}, "2m"), ({"FREQ": "x"}, ""), ({}, ""),
])
def test_bands(logbook, fields, band):
    assert logbook.band(fields) == band


@pytest.mark.parametrize("pattern, text, matches", [
    ("A*A", "A", False), ("A*A", "AA", True), ("*", "", True), ("*B*C*", "ABXC", True), ("*C*B*", "ABXC", False),
    ("A*B*B", "AB", False), ("A*B*B", "ABB", True), ("A**B", "AB", True), ("A[1]", "A1", False), ("A", "AB", False),
])
def test_wildcards(logbook, pattern, text, matches):
    assert logbook.glob(pattern, text) is matches


def test_the_dxcc_table(logbook):
    assert len(logbook.DXCC) == 402 and 0 not in logbook.DXCC
    assert (logbook.DXCC[1], logbook.DXCC[339], logbook.DXCC[522]) == ("CANADA", "JAPAN", "REPUBLIC OF KOSOVO")
    assert [logbook.country({"DXCC": n, "COUNTRY": "x"}) for n in ("0", "001", "9999", "١")] == ["X", "CANADA", "X", "X"]


def test_files_names_links_and_problems(plugin, adif, logbook, tmp_path, monkeypatch):
    for name in ("a/x.adi", "b/x.adi", "b/w.ADIF", ".hidden/y.adi", "b/.z.adi", "b/readme.txt"):
        _write(tmp_path / "t" / name, MAIN)
    _write(tmp_path / "t/empty.adi", "hello")
    (tmp_path / "t/link.adi").symlink_to(_write(tmp_path / "outside.adi", MAIN))
    tools = _tools(plugin, tmp_path / "t", tmp_path / "t/a/x.adi", tmp_path / "none")
    out = tools["qso_search"](call="ZZ9")
    assert [log["log"] for log in out["logs"]] == ["x.adi", "w.ADIF", "x (2).adi"]
    assert out["problems"] == [f"{tmp_path / 'none'}: no such file or folder", "empty.adi: no ADIF contacts in it"]
    assert tools["qso_search"](log="x (2).adi")["total"] == 5
    assert "no configured log is named '../outside.adi'" in tools["qso_search"](log="../outside.adi")["error"]
    monkeypatch.setattr(logbook, "MAX_CALL_BYTES", len(MAIN) + 5)
    assert "x (2).adi and the logs after it were not read" in _tools(plugin, tmp_path / "t/a", tmp_path / "t/b/x.adi")[
        "qso_search"]()["problems"][0]
    monkeypatch.setattr(adif, "MAX_FILE_BYTES", 100)
    assert "larger than" in _tools(plugin, tmp_path / "t/a")["qso_search"]()["problems"][0]


@pytest.mark.parametrize("tool, args, message", [
    ("qso_stats", {}, "by must be one of"), ("qso_stats", {"by": "band", "then_by": "x"}, "then_by must be"),
    ("qso_stats", {"by": ["band"]}, "by must be"), ("qso_search", {"limit": 101}, "from 1 to 100"),
    ("qso_search", {"offset": True}, "offset must be"), ("qso_search", {"call": 5}, "call must be text"),
    ("qso_search", {"text": "x" * 201}, "at most 200"), ("qso_search", {"date_from": "16.9.2025"}, "a date like"),
    ("qso_search", {"confirmed": "yes"}, "confirmed must be"), ("qso_search", {"details": "x"}, "details must be"),
])
def test_bad_arguments_are_reported(tools, tool, args, message):
    assert message in tools[tool](**args)["error"]


def test_hostile_files_are_read_quickly(plugin, tmp_path):
    start = time.monotonic()
    end = "<CALL:2>A1<EOR>"
    for number, body in enumerate((
            "<" * 1_000_000, "<A:1>" * 200_000, "<é:999999999>é" * 70_000, "<A:2>é" + " " * 1_000_000,
            "<A:99999999999999999999>x" * 30_000, "<A:3>é  " * 100_000, "<CALL:500000>" + "/" * 500_000,
            "<A:900000>x<EOR>" * 50_000, "<A:900000>x" * 80_000,
            f"<POTA_REF:900000>{'A,' * 450_000}", "".join(f"<POTA_REF:5>{n:05}<EOR>" for n in range(100_000)),
            "<CALL:400000>" + "AB" * 200_000)):
        tools = _tools(plugin, _write(tmp_path / f"{number}.adi", "<X:1>x" + body + end))
        assert "error" not in tools["qso_search"](call="*A*B*A*C*", details=True)
        assert "error" not in tools["qso_search"](details=True)
        assert "error" not in tools["qso_stats"](by="park", then_by="call")
    deep = "<ADX>" + "<A>" * 200_000
    assert "not readable" in _tools(plugin, _write(tmp_path / "d.adx", deep))["qso_search"]()["problems"][0]
    assert time.monotonic() - start < 30


def test_limits(plugin, logbook, tmp_path, monkeypatch):
    many = "".join(qso(CALL=f"A{n}", NOTES="n" * 3_000, OTHER="o" * 900) for n in range(2_500))
    tools = _tools(plugin, _write(tmp_path / "m.adi", many))
    out = tools["qso_search"](limit=100, details=True)
    assert len(json.dumps(out)) < 130_000 and "only the first" in out["shortened"] and out["total"] == 2_500
    assert len(tools["qso_search"](call="A1", details=True)["contacts"][0]["fields"]["NOTES"]) == 1_001
    monkeypatch.setattr(logbook, "MAX_GROUPS", 10)
    out = tools["qso_stats"](by="call")
    assert out["groups_total"] == 10 and "more than 10 groups" in out["problems"][0]
    monkeypatch.setattr(logbook, "MAX_SECONDS", -1)
    out = tools["qso_stats"](by="call")
    assert out["contacts"] == 1_000 and any("stopped reading" in p for p in out["problems"])


def test_nothing_is_written_and_no_network(tools, tmp_path, monkeypatch):
    def snapshot():
        return {p: (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
                for p in tmp_path.rglob("*") if p.is_file()}

    def refuse(*args, **kwargs):
        raise AssertionError("network access")
    before = snapshot()
    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    assert "error" not in tools["qso_search"](details=True) and "error" not in tools["qso_stats"](by="country")
    assert snapshot() == before


def test_real_logs_match_adif_io(plugin, adif, logbook):
    paths = [Path(p) for p in os.environ.get("ADIF_LOGBOOK_REAL", "").split(os.pathsep) if p]
    if not paths:
        pytest.skip("set ADIF_LOGBOOK_REAL to ADIF files or folders")
    adif_io = pytest.importorskip("adif_io")
    contacts = fields = 0
    for path in logbook.discover(paths, []).values():
        if path.suffix.lower() == ".adx":
            continue
        ours = list(adif.read(path, {}, []))
        theirs, _ = adif_io.read_from_string(path.read_bytes().decode("utf-8-sig", "replace"))
        assert len(ours) == len(theirs), path.name
        for mine, other in zip(ours, theirs):
            contacts += 1
            for key, value in other.items():
                # It reads the header of a log that starts with "<" as part of the first contact.
                if value.strip() and value.isascii() and key not in (
                        "PROGRAMID", "PROGRAMVERSION", "ADIF_VER", "CREATED_TIMESTAMP"):
                    fields += 1
                    assert mine[key].splitlines() == value.strip().splitlines(), (path.name, key)
    for by in logbook.GROUPS:
        assert "error" not in _tools(plugin, *paths)["qso_stats"](by=by, then_by="band")
    print(contacts, "contacts,", fields, "fields compared")
    assert contacts
