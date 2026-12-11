"""Works around a crash in the Twin: `steady_city.py scripts/sim_api.gd`, on the image's copy, never the Twin team's file.

The Twin builds its large `read_all` and `snapshot` answers on a worker thread, and building them reads the scene, which Godot allows
only on the main thread: it crashed with signal 11 (sim_api.gd, the task in `_answer`), twice in one morning. Here the answer is built
on the main thread instead: a longer frame, no window to stutter. Drop this once the Twin team has fixed it.
"""

import re
import sys
from pathlib import Path

TASK = re.compile(r'holder\["task"\] = WorkerThreadPool\.add_task\(func\(\) -> void:(?P<body>.*?holder\["text"\] = JSON\.stringify\(\{[^\n]*\}\)\))\n', re.S)


def steady(source: str) -> str:
    fixed, count = TASK.subn(lambda m: f"(func() -> void:{m['body']}.call()\n", source)
    if count != 1:
        sys.exit("the Twin's sim_api.gd has changed: check whether the worker-thread crash is fixed, then update or drop deploy/city/steady_city.py")
    return fixed


if __name__ == "__main__":
    path = Path(sys.argv[1])
    path.write_text(steady(path.read_text(encoding="utf-8")), encoding="utf-8")
    print("read_all is built on the main thread")
