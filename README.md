# hermes-adif-logbook

A [Hermes Agent](https://github.com/NousResearch/hermes-agent) plugin for **amateur radio logs in
ADIF files**, the format nearly every logging program exports. The agent can tell whether and when you
worked a station, and count your contacts by band, mode, country, state, grid, park and so on, with
how many are confirmed.

Everything is read on your machine, read-only, with Python's standard library. This plugin is not
affiliated with the ADIF developers, the ARRL, or any logging program or service.

## Tools

| Tool | What it does |
|---|---|
| `qso_search` | Contacts by callsign (`*` stands for anything), country, band, mode, dates, state, grid, park, summit or island, text and confirmation, newest first. `details` shows every field the log has. |
| `qso_stats` | Counts by one or two of: call, band, mode, country, continent, state, grid, CQ or ITU zone, year, month, day, park, summit, island, contest, your own park, summit or call. Takes the same filters. |

Questions they answer: "Have I worked K1ABC on 40 m?", "How many countries have I confirmed on LoTW?",
"Which states are missing on FT8?", "How many contacts per month this year?"

They are offered to the model only while at least one path is configured.

## Install

```bash
hermes plugins install adif-logbook --enable
```

## Configure

```yaml
plugins:
  entries:
    adif-logbook:
      settings:
        paths:                  # ADIF files, or folders to look for .adi, .adif and .adx files in
          - ~/Documents/log.adi
```

Subfolders are searched. Hidden folders and symbolic links are skipped. Most logging programs keep
their own database and export ADIF on request, so the answers are as fresh as your last export.

## How it counts

- **Country** is the DXCC entity by the number in the log, because programs spell the names
  differently. A contact without a number is grouped by the name as written, and `without_dxcc_number`
  says how many there are. The country is never guessed from the callsign.
- **Confirmed** means a received QSL card, LoTW, eQSL or DCL confirmation (`QSL_RCVD`, `LOTW_QSL_RCVD`,
  `EQSL_QSL_RCVD` and `DCL_QSL_RCVD` with `Y` or `V`), each counted separately too. Which of them an
  award accepts is up to its rules. Confirmations that only a service knows (QRZ.com, Club Log) do not count.
- **Mode**: the submode where there is one, so that `MFSK` with `FT4` and a plain `FT4` are the same.
  USB and LSB are SSB.
- **Band**: the one written, or the one the frequency lies in.
- **The same contact in two logs** counts twice. `repeated_contacts` says how many entries have the same
  call, minute, band and mode as another.

What logging programs write differently is handled: text as UTF-8 or Windows-1252, even mixed in one
file, and field lengths counted in characters, UTF-16 units or bytes. A length that runs past the end
of its contact is reported under `problems`.

## What it does on your machine (disclosure)

- **Reads only** `.adi`, `.adif` and `.adx` files in the folders you configure, and the files you name.
  A tool's `log` argument only picks among the files found there.
- **What a tool returns goes to the model** you use: callsigns, names, places and comments. With
  `details` this is every field of the contact, which can include the other operator's postal and
  e-mail address.
- **Writes nothing**, and keeps nothing between calls.
- **No network, no commands, no credentials, no background work.**
- **Bounded.** Files over 128 MB are not read. A call reads at most 256 MB, for at most 60 seconds, and
  counts at most 200,000 groups. An answer has about 120,000 characters at most. Whatever is left out
  is reported.

## Tested with

- Exports of nine logging programs (N3FJP, MacLoggerDX, SKCCLogger, DXKeeper, HAMLOG.ONLINE, HAMRS,
  Ham Radio Deluxe, KLog, Log4OM): all 91 contacts are found, and all 2,727 plain-text fields agree with
  [adif-io](https://pypi.org/project/adif-io/).
- Counting a log of 66,000 contacts (63 MB) takes about 2 s (Apple M4, Python 3.14).

## Development

```bash
python -m pip install pytest adif-io
python -m pytest -c tests/pytest.ini tests
ADIF_LOGBOOK_REAL=/path/to/logs python -m pytest -c tests/pytest.ini tests -k real
hermes plugins validate .
```

`tables.py` holds the band and DXCC tables of the [ADIF 3.1.8 specification](https://adif.org/).

## License

MIT
