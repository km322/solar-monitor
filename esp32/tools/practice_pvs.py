"""The app's practice PVS (solar_monitor.dev.mockpvs) with as many panels as a big home has.

``python3 esp32/tools/practice_pvs.py --port 18443 --panels 48``. With 48 panels the panel reply is
about 29 KB, so it arrives in full 16 KB TLS records, the largest a PVS can send.
"""

import argparse
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from solar_monitor.dev import mockpvs  # noqa: E402

PREFIX = "/sys/devices/inverter/"


def with_panels(variables: dict[str, str], count: int) -> dict[str, str]:
    """``variables`` with ``count`` panels: copies of the sample's first one, each a little different."""
    sample = {
        name[len(PREFIX) + 2 :]: value for name, value in variables.items() if name.startswith(f"{PREFIX}0/")
    }
    result = {name: value for name, value in variables.items() if not name.startswith(PREFIX)}
    for index in range(count):
        panel = dict(sample)
        panel["sn"] = f"E{index + 1:014d}"
        panel["p3phsumKw"] = f"{float(sample['p3phsumKw']) * (1 - 0.002 * index):.6f}"
        panel["ltea3phsumKwh"] = f"{float(sample['ltea3phsumKwh']) - 3 * index:.6f}"
        result.update({f"{PREFIX}{index}/{field}": value for field, value in panel.items()})
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18443)
    parser.add_argument("--panels", type=int, default=48)
    args = parser.parse_args()
    variables = with_panels(mockpvs.load_fixture_variables(), args.panels)
    mockpvs.load_fixture_variables = lambda: variables
    with mockpvs.MockPVS(args.port) as mock:
        print(f"Practice PVS with {args.panels} panels at {mock.address}", flush=True)
        threading.Event().wait()


if __name__ == "__main__":
    main()
