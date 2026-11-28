# Fixtures

Real or real-shaped PVS responses used by the tests and the practice PVS.

| File | Source |
|---|---|
| `pvs6.json` | Verbatim from SunStrong's pypvs repo, `tests/fixtures/pvs6.json` at commit `bee41e6`. An anonymized capture of a real PVS6 (build 61845), as `fmt=obj` name/value pairs. |
| `pvs5.json` | Same repo and commit, `tests/fixtures/pvs5.json`. A PVS5 capture. |
| `livedata_pv_only.json` | `LIVEDATA_ANON` from pypvs `tests/test_varserver_models.py` at the same commit. Values were turned into strings to match what the PVS really sends, and `SAMPLE_UNIX` was filled in as 2026-04-10T11:30:00Z. |

Captures from the real PVS are saved under `captures/` by `python3 -m solar_monitor.check`. Copy the useful ones here once you have them.
