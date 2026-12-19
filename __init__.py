"""Amateur radio logs for Hermes: find and count contacts in ADIF files, offline and read-only.

Configure ``plugins.entries.adif-logbook.settings.paths`` with ADIF files or folders holding them (see
README.md). The plugin registers two fixed tools, offered to the model only while a path is configured.
Everything is read locally with the standard library; nothing is written and nothing goes over the
network.
"""
from __future__ import annotations

import json
import logging
import re

from . import logbook, schemas

logger = logging.getLogger(__name__)

TOOLSET = "adif_logbook"
MAX_ARGUMENT_CHARS = 200


class _BadArgument(ValueError):
    pass


def _filters(args: dict) -> dict[str, str]:
    out = {}
    for key in ("call", "country", "band", "mode", "date_from", "date_to", "state", "grid", "reference", "text",
                "confirmed", "log"):
        value = args.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        if not isinstance(value, str) or len(value) > MAX_ARGUMENT_CHARS:
            raise _BadArgument(f"{key} must be text of at most {MAX_ARGUMENT_CHARS} characters")
        out[key] = value.strip()
        if key.startswith("date_") and not re.fullmatch(r"[0-9]{4}(-[0-9]{2}(-[0-9]{2})?)?", out[key]):
            raise _BadArgument(f"{key} must be a date like 2025, 2025-09 or 2025-09-16")
    if out.get("confirmed", "any") not in ("any", "none", "card", "lotw", "eqsl", "dcl"):
        raise _BadArgument("confirmed must be any, none, card, lotw, eqsl or dcl")
    return out


def _number(args: dict, key: str, default: int, low: int, high: int) -> int:
    value = args.get(key)
    if value is None:
        return default
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise _BadArgument(f"{key} must be an integer from {low} to {high}")
    return value


def register(ctx):
    def paths():
        return logbook.configured_paths(ctx.get_config("paths", default=[]))

    def common(args):
        chosen = paths()
        if not chosen:
            raise logbook.SettingsError("no paths are configured (plugins.entries.adif-logbook.settings.paths)")
        wanted = _filters(args)
        page = _number(args, "limit", 20, 1, 100), _number(args, "offset", 0, 0, 100_000)
        return logbook.Logbook(chosen, wanted.pop("log", None)), wanted, page

    def search(args):
        details = args.get("details")
        if details not in (None, True, False):
            raise _BadArgument("details must be true or false")
        book, wanted, page = common(args)
        return logbook.search(book, wanted, bool(details), *page)

    def stats(args):
        by, then_by = args.get("by"), args.get("then_by") or None
        for key, value in (("by", by), ("then_by", then_by)):
            if (value is not None or key == "by") and value not in list(logbook.GROUPS):
                raise _BadArgument(f"{key} must be one of: " + ", ".join(logbook.GROUPS))
        book, wanted, page = common(args)
        return logbook.stats(book, wanted, by, then_by, *page)

    def handler(name, work):
        def handle(args: dict, **kwargs) -> str:
            try:
                result = work(args or {})
            except (_BadArgument, logbook.SettingsError, logbook.LookupFailed) as exc:
                result = {"error": str(exc)}
            except Exception as exc:
                logger.warning("%s failed: %s", name, exc)
                result = {"error": f"{name} failed: {exc}"}
            return json.dumps(result, ensure_ascii=False)
        return handle

    def available() -> bool:
        try:
            return bool(paths())
        except logbook.SettingsError:
            return False

    for name, schema, work, description in (
        ("qso_search", schemas.QSO_SEARCH, search, "Find contacts in amateur radio logs"),
        ("qso_stats", schemas.QSO_STATS, stats, "Count contacts by band, mode, country and so on"),
    ):
        ctx.register_tool(name=name, toolset=TOOLSET, schema=schema, handler=handler(name, work),
                          check_fn=available, description=description)
