"""Runner readings shared by the CLI supervisor and sandboxed observations."""
from pathlib import Path
import re
import subprocess
import sys
import time

BOOT = re.compile(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}")


def identity():
    try:
        if sys.platform == "darwin":
            value = subprocess.check_output(
                ["/usr/sbin/sysctl", "-n", "kern.bootsessionuuid"],
                timeout=2, stderr=subprocess.DEVNULL).decode()
        else:
            value = Path("/proc/sys/kernel/random/boot_id").read_text()
        value = value.strip()
        return value if BOOT.fullmatch(value) else None
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return None


def sample():
    """Never let optional telemetry change a supervisor outcome."""
    try:
        if sys.platform == "darwin":
            elapsed, awake = time.CLOCK_MONOTONIC, time.CLOCK_UPTIME_RAW
        else:
            elapsed, awake = time.CLOCK_BOOTTIME, time.CLOCK_MONOTONIC
        return [time.clock_gettime_ns(elapsed) // 1000000,
                time.clock_gettime_ns(awake) // 1000000]
    except (AttributeError, OSError, ValueError):
        return None
