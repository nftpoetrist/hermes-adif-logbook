"""Tool schemas the model reads."""

from .logbook import GROUPS

_FILTERS = {
    "call": {"type": "string",
             "description": "Callsign; * stands for anything (DL*). K1ABC also finds K1ABC/P and VE3/K1ABC."},
    "country": {"type": "string", "description": "Words of the country (DXCC entity) name, or its DXCC number."},
    "band": {"type": "string", "description": "e.g. 20m, 70cm."},
    "mode": {"type": "string", "description": "e.g. CW, SSB, FT8. Modes and submodes both match."},
    "date_from": {"type": "string", "description": "UTC date: YYYY, YYYY-MM or YYYY-MM-DD, included."},
    "date_to": {"type": "string", "description": "UTC date: YYYY, YYYY-MM or YYYY-MM-DD, included."},
    "state": {"type": "string", "description": "State or province code of the other station, e.g. VT."},
    "grid": {"type": "string", "description": "Start of the other station's grid square, e.g. JO62."},
    "reference": {"type": "string",
                  "description": "A park, summit or island of either side, e.g. US-5033, W2/WE-003, EU-005."},
    "text": {"type": "string", "description": "Text in any field, such as a name or a comment."},
    "confirmed": {"type": "string", "enum": ["any", "none", "card", "lotw", "eqsl", "dcl"],
                  "description": "Only contacts confirmed in this way: QSL card, LoTW, eQSL, DCL, any or none of them."},
    "log": {"type": "string", "description": "Only this log, named as the results list it."},
}
_PAGE = {
    "limit": {"type": "integer", "minimum": 1, "maximum": 100, "description": "Default 20."},
    "offset": {"type": "integer", "minimum": 0, "description": "Pass next_offset back to read on."},
}

QSO_SEARCH = {
    "name": "qso_search",
    "description": (
        "Find contacts (QSOs) in the user's amateur radio logs (ADIF), newest first: whether and when a station was "
        "worked, on which band and mode, and how it was confirmed. All filters given must match. Times are UTC."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            **_FILTERS,
            "details": {"type": "boolean", "description": "Every field the log has, instead of the usual ones."},
            **_PAGE,
        },
    },
}

QSO_STATS = {
    "name": "qso_stats",
    "description": (
        "Count contacts (QSOs) in the user's amateur radio logs by band, mode, country and so on, with how many are "
        "confirmed. groups_total is the number of different ones worked (such as countries), groups_confirmed how "
        "many of them have a confirmed contact. repeated_contacts counts entries with the "
        "same call, minute, band and mode as another one, such as in two logs; they are included in every number. "
        "Contacts without_dxcc_number are grouped by the country name as written. Takes the same filters as qso_search. Use this instead of counting."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "by": {"type": "string", "enum": list(GROUPS), "description": "What to count by."},
            "then_by": {"type": "string", "enum": list(GROUPS),
                        "description": "Split each group further, e.g. by country, then_by band."},
            **_FILTERS,
            **_PAGE,
        },
        "required": ["by"],
    },
}
