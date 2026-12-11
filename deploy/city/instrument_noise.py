"""Gives the Twin's simulated sensors the noise a real instrument has: `instrument_noise.py scripts/environment_system.gd`, on the image's copy.

The Twin rounds its readings to 0.1, which erases the little noise it has: water at 0.0, a meter at 12.4, unchanged for minutes. The
Guardian's model, trained on real sensors, calls such a series a stuck one, so every flood gauge and meter was untrusted
(INTEGRATION.md). With +-0.1 added, the same city's recorded windows pass. Counts and on/off states stay exact. A sensor that really
freezes is hidden by this too: the Twin simulates none today. Off with CITY_SENSOR_NOISE=0; drop once the Twin has instrument noise.
"""

import sys
from pathlib import Path

LINE = '\treturn {"value":snappedf(value, 0.1), "unit":unit}\n'
NOISY = '''\tif not metric in ["vehicle_count", "supply_status", "wind_direction"]:
\t\tvar jittered := value + randfn(0.0, 0.1)
\t\tvalue = jittered if value < 0.0 else absf(jittered)
\t\tif unit == "%":
\t\t\tvalue = minf(value, 100.0)
\treturn {"value":snappedf(value, 0.01), "unit":unit}
'''


def noisy(source: str) -> str:
    if source.count(LINE) != 1:
        sys.exit("the Twin's environment_system.gd has changed: check whether its sensors have noise now, then update or drop deploy/city/instrument_noise.py")
    return source.replace(LINE, NOISY)


if __name__ == "__main__":
    path = Path(sys.argv[1])
    path.write_text(noisy(path.read_text(encoding="utf-8")), encoding="utf-8")
    print("the simulated sensors have instrument noise")
