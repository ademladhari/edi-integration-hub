"""The health check of a worker container: `python -m hub_common.health`."""

import os
import re
import sys
import time
import urllib.request

LIMIT = 60  # seconds without a sign of life


def is_healthy(port: int, now: float) -> bool:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=3) as response:
        text = response.read().decode()
    found = re.search(r"^hub_worker_alive_timestamp_seconds (\S+)$", text, re.MULTILINE)
    return found is not None and now - float(found[1]) < LIMIT


if __name__ == "__main__":
    sys.exit(0 if is_healthy(int(os.environ.get("HUB_METRICS_PORT", "8000")), time.time()) else 1)
