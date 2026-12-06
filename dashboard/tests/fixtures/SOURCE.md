# Scorecard test fixture

`dynamic.json` and `static.json` are trimmed from one real capture of the two public feeds.
They are plain UTF-8 JSON, not zip; the tests zip them in memory with a BOM, as served.

## Source

| File | URL |
|---|---|
| `dynamic.json` | `https://electrokinisi.yme.gov.gr/public/static_files/GR.IDRO.dynamic.data.latest.json.zip` |
| `static.json` | `https://electrokinisi.yme.gov.gr/public/static_files/GR.IDRO.static.data.latest.json.zip` |

Captured once by hand at **2026-12-06T06:08:10Z**. The tests use this time as `now`. The
full capture held 4,372 locations in each file, 44 of them unpublished, and no dynamic
location missing from the static file.

## Selection

32 locations, operators PPC, NRG and LDL plus two locations pulled in by a shared uid:

- For each of PPC, NRG and LDL, in that order: the first 8 published locations by id and
  the first unpublished location by id (LDL has none).
- For PPC and NRG: every published location holding the first uid, by sort order, that
  sits at two or more published locations with differing dynamic status. For PPC that is
  `GR-PPC-E0000001996-2` (two PPC locations). For NRG it is `974`, which also brings in
  `GR-JLT-S57` and `GR-WAV-S149`.
- One published PPC location with a tariffed connector, `GR-PPC-Scs32679-L`, since the
  first eight have none. NRG's first eight already hold both tariff modes.

What the selection covers: two unpublished locations (`GR-PPC-Scs32624-L`, `GR-NRG-S16`),
duplicate uids with conflicting status within one operator and across three operators,
bulk stamps (every LDL EVSE shares one `last_updated`), connectors with and without
`_openapiTariffs`, and DC connectors.

## Trimming

- `dynamic.json`: the selected locations as served, less the location `name`, which
  carries business names and is not read; plus the top-level `status` and `statusDesc`.
- `static.json`: the same locations with only `id`, `publish`, `evses[].uid` and
  `evses[].connectors[].id` and `power_type`, the fields the code reads.
- **One deliberate change:** `GR-LDL-S38393180` is left out of `static.json`, so the
  dynamic-only rule (finding 6) has a case. In the full capture it was in both files.

Regenerate only by repeating a capture and this selection. Never edit the records by hand.
