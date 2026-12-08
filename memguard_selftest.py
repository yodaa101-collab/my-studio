"""Synthetic watchdog checks. No worker, model, network, or Windows changes."""
from dataclasses import replace
from threading import Event
import time

from memguard import (
    GB, GIB, MB, Guard, GuardAbort, Limits, Rules, Sample, bounded_call, cancel_worker,
)


def sample(t, free=16 * GB, commit=20 * GB, limit=60 * GB):
    return Sample(free, commit, limit, t, f"synthetic+{t:.3f}s")


def expect(actual, expected):
    if actual != expected:
        raise AssertionError(f"Expected {expected!r}, got {actual!r}")


def replay(samples, limits=Limits(), baseline=None):
    rules = Rules(baseline or sample(0), limits)
    expect(rules.preflight(), [])
    for current in samples:
        rule = rules.check(current)
        if rule:
            return rule, current.monotonic
    return None


def preflight():
    limits = Limits()
    expect(Rules(sample(0, free=12 * GB, commit=30 * GB), limits).preflight(), [])
    expect(Rules(sample(0, free=12 * GB - 1), limits).preflight(), ["preflight_free_ram"])
    expect(Rules(sample(0, commit=30 * GB + 1), limits).preflight(), ["preflight_commit"])
    events = []
    guard = Guard(lambda: sample(0, free=11 * GB, commit=31 * GB),
                  lambda name, **fields: events.append((name, fields)))
    expect(guard.start(), False)
    guard.close()
    expect(guard.samples, 0)
    expect(guard.abort["failed_rules"], ["preflight_free_ram", "preflight_commit"])
    expect(len(events), 1)
    print("PASS preflight RAM and commit separately and together, with inclusive safe boundaries")


def hard_and_time():
    expect(replay([sample(0.5, commit=57_600 * MB - 1, limit=64 * GB),
                   sample(1, commit=57_600 * MB, limit=64 * GB)]), ("hard_commit", 1))
    expect(replay([sample(0.5, commit=44 * GB - 1, limit=50 * GB),
                   sample(1, commit=44 * GB, limit=50 * GB)]), ("hard_commit", 1))
    cap = (32 + 48) * GIB
    expect(replay([sample(0.5, limit=cap), sample(1, limit=cap + 1)]),
           ("hard_limit_growth", 1))
    expect(replay([sample(0.5, free=199 * MB), sample(1, free=200 * MB),
                   sample(1.5, free=199 * MB), sample(2, free=199 * MB)]),
           ("hard_free_ram", 2))
    expect(replay([sample(1199.5), sample(1200)]), ("case_timeout", 1200))
    print("PASS current-limit ratio, 6 GB reserve, physical RAM + pagefile cap, hard RAM, 1200 s")


def soft_and_phase7():
    # Isolate the effect of bouncing both over the old cutoff and over the new cutoff.
    phases = [sample(i / 2, free=3_543_040 if i % 2 else 1_200 * MB)
              for i in range(1, 81)]
    expect(replay(phases), ("soft_free_ram", 20))
    baseline = sample(0, commit=19_780_898_816, limit=59_455_561_728)
    commit_trace = [replace(s, commit_limit_bytes=baseline.commit_limit_bytes,
                            committed_bytes=20 * GB + int(s.monotonic * 4.3 * GB))
                    for s in phases[:16]]
    expect(replay(commit_trace, baseline=baseline), ("hard_commit", 8))
    expect(replay([sample(1, free=3_543_040, commit=67_367 * MB, limit=68_094 * MB)],
                  baseline=baseline), ("hard_commit", 1))
    expect(replay([sample(1, free=3_543_040), sample(1.5, free=3_543_040)],
                  baseline=baseline), ("hard_free_ram", 1.5))
    # Five seconds low every 32 s must never add up across windows.
    expect(replay(sample(i / 2, free=500 * MB if i % 64 in range(1, 11) else 2 * GB)
                  for i in range(1, 257)), None)
    # A low segment straddling the window boundary is clipped, including fractional seconds.
    rules = Rules(sample(0), Limits())
    for current in [sample(0.25, free=500 * MB), sample(5.25),
                    sample(26, free=500 * MB), sample(31)]:
        expect(rules.check(current), None)
    expect(rules.low_seconds, 9.25)
    print("PASS rolling window recovers, expires and clips; synthetic Phase 7 trips e at 20 s or b at 8 s")


def framing_fixed():
    baseline = sample(0, 20_780_326_912, 20_762_771_456, 59_455_561_728)
    expect(replay([
        sample(58.5, 10_336_641_024, 53_267_996_672, 73_808_957_440),
        sample(59.5, 10_248_540_160, 53_317_353_472, 74_955_878_400),
        sample(60.016, 10_206_191_616, 53_388_222_464, 74_955_878_400),
    ], baseline=baseline), None)
    print("PASS 13:11 trigger and cleanup samples allow growth with available RAM and commit headroom")


def hung_api():
    limits = replace(Limits(), interval=0.01, api_seconds=0.08, idle_seconds=0.25)
    calls, events, counts_at_stop = [], [], []
    release, poll_entered = Event(), Event()
    counter = 0

    def read():
        nonlocal counter
        counter += 1
        return sample(time.monotonic(), commit=(54 if poll_entered.is_set() else 20) * GB)

    def call(path, payload, timeout):
        calls.append((path, payload))
        if path.startswith("/history"):
            poll_entered.set()
        if path == "/interrupt" or path.startswith("/history"):
            release.wait(5)
        return {}

    guard = Guard(read, lambda name, **fields: events.append((name, fields)), limits)
    expect(guard.start(), True)
    try:
        try:
            bounded_call(call, "/history/test", timeout=1, abort=guard.triggered)
        except GuardAbort:
            pass
        else:
            raise AssertionError("Memory guard failed to break out of hung history")
        before_cancel = guard.samples
        outcome = cancel_worker(call, lambda: counts_at_stop.append(guard.samples),
                                "test", guard.emit, limits)
        expect(guard.abort["rule"], "hard_commit")
        expect(outcome["worker_stopped"], True)
        expect(outcome["queue_idle"], False)
        expect(calls, [("/history/test", None), ("/queue", {"delete": ["test"]}),
                       ("/interrupt", {"prompt_id": "test"})])
        if not counts_at_stop or counts_at_stop[0] <= before_cancel:
            raise AssertionError("Samples did not advance during hung cancellation")
    finally:
        release.set()
        guard.close()
    expect([name for name, _ in events], ["memguard_abort", "memguard_warning"])
    print("PASS memory sampling and owned-stop fallback with hung history and interrupt")


def cancellation():
    limits = replace(Limits(), interval=0.01, api_seconds=0.1, idle_seconds=0.05)
    stops = []

    def cancel(queue, stop_after_idle=False):
        def call(path, payload, timeout):
            return queue if payload is None else {}

        return cancel_worker(call, lambda: stops.append("stop"), "test", lambda *a, **k: None,
                             limits, stop_after_idle=stop_after_idle)

    idle = {"queue_running": [], "queue_pending": []}
    expect(cancel(idle)["worker_stopped"], False)
    expect(cancel(idle, "release cached model memory")["worker_stopped"], True)
    expect(cancel({"queue_running": [1], "queue_pending": []})["worker_stopped"], True)
    expect(stops, ["stop", "stop"])
    print("PASS responsive idle, cached-memory release after idle, and busy-queue deadline fallback")


def main():
    preflight()
    hard_and_time()
    soft_and_phase7()
    framing_fixed()
    hung_api()
    cancellation()
    print("All memguard simulations passed.")


if __name__ == "__main__":
    main()
