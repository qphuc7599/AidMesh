"""Offline calibration and append-only collection for an authorized lab session."""

from pathlib import Path
import os, sys, time, json, subprocess, math


def offset_error(offset_ms, dispersion_ms, rtt_ms):
    if (
        not all(map(math.isfinite, (offset_ms, dispersion_ms, rtt_ms)))
        or min(dispersion_ms, rtt_ms) < 0
    ):
        raise ValueError("clock bound")
    return abs(offset_ms) + dispersion_ms + rtt_ms / 2


def joules(samples):
    pairs = list(zip(samples, samples[1:]))
    if not pairs or any(t <= s or min(a, b) < 0 for (s, a), (t, b) in pairs):
        raise ValueError("invalid power samples")
    return sum((t - s) * (a + b) / 2 for (s, a), (t, b) in pairs)


def log(path, trial, role, kind, size):
    if role not in ("site", "relay", "gateway", "observer") or kind not in (
        "request",
        "intent",
        "claim",
        "observation",
        "ambiguous",
        "close",
        "receipt",
        "restart",
        "timeout",
        "forward",
        "idle_start",
        "idle_end",
    ):
        raise ValueError("unknown event")
    if not trial.isalnum() or size < 0:
        raise ValueError("invalid trial")
    with path.open("a") as f:
        f.write(
            json.dumps(
                dict(
                    trial=trial,
                    role=role,
                    kind=kind,
                    utc_ns=time.time_ns(),
                    monotonic_ns=time.monotonic_ns(),
                    payload_bytes=size,
                )
            )
            + "\n"
        )
        f.flush()
        os.fsync(f.fileno())


if __name__ == "__main__":
    if sys.argv[1] == "clock":
        report = (
            subprocess.check_output(["chronyc", "-c", "tracking"], text=True).strip().split(",")
        )
        if report[-1] != "Normal":
            raise ValueError("clock unsynchronized")
        print(
            offset_error(
                float(report[4]) * 1000, float(report[11]) * 1000, float(report[10]) * 1000
            )
        )
    else:
        log(Path(sys.argv[1]), *sys.argv[2:5], int(sys.argv[5]))
