# Fixtures

Real or real-shaped PVS responses used by the tests and the practice PVS.

| File | Source |
|---|---|
| `pvs6.json` | Verbatim from SunStrong's pypvs repo, `tests/fixtures/pvs6.json` at commit `bee41e6`. An anonymized capture of a real PVS6 (build 61845), as `fmt=obj` name/value pairs. |
| `check_output_mock.txt`, `check_output_unreachable.txt` | What `python3 -m solar_monitor.check` prints for a practice run and for an unreachable PVS, with every run of digits written as `9`. |
| `livedata_pv_only.json` | `LIVEDATA_ANON` from pypvs `tests/test_varserver_models.py` at the same commit. Values were turned into strings to match what the PVS really sends, and `SAMPLE_UNIX` was filled in as 2026-04-10T11:30:00Z. |

Captures from the real PVS are saved under `captures/` by `python3 -m solar_monitor.check`, with the PVS serial masked and the panel and meter serial numbers replaced by placeholders. Never commit a capture as it is: before copying one here, scrub any serial number, MAC address or other identifier still in it, the way `pvs6.json` was anonymized.

## pypvs license

The pypvs-derived fixtures are used under pypvs's MIT License:

```text
Copyright (c) 2025 SunStrong Management

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
