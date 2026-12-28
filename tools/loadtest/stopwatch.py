"""Finds the bottleneck: where does the processor's time go under a burst? (`make load-profile`)

Sends traffic for a good minute, and puts a processor with a stopwatch (steps.py) in the place of
the normal one. That one comes back at the end, and the count at the end must be perfect as well.
"""

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ("docker", "compose", "--env-file", ".env", "-f", "ops/docker-compose.yml")
RATE, MINUTES, MEASURED = "83.3", "1.1", "40"  # messages per second, minutes, seconds


def compose(*arguments: str) -> None:
    subprocess.run([*COMPOSE, *arguments], cwd=ROOT, check=True, capture_output=True)


def main() -> int:
    command = [sys.executable, "tools/generator/simulate.py", "--rate", RATE, "--minutes", MINUTES]
    traffic = subprocess.Popen(command, cwd=ROOT)
    try:
        time.sleep(6)
        compose("stop", "processor")
        script = f"{ROOT / 'tools' / 'loadtest' / 'steps.py'}:/steps.py:ro"
        subprocess.run(
            [
                *(*COMPOSE, "run", "--rm", "--no-deps", "--volume", script),
                *("processor", "python", "/steps.py", MEASURED),
            ],
            cwd=ROOT,
            check=True,
        )
    finally:
        compose("start", "processor")
        result = traffic.wait()
    return result


if __name__ == "__main__":
    sys.exit(main())
