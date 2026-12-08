"""System-wide Windows memory guard and bounded cancellation for a private worker."""
from collections import deque
import ctypes
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from threading import Event, Thread
import time

GB = 10**9
MB = 10**6
GIB = 2**30


@dataclass(frozen=True)
class Limits:
    interval: float = 0.5
    preflight_free: int = 12 * GB
    preflight_commit_ratio: float = 0.50
    hard_commit_ratio: float = 0.90
    commit_reserve: int = 6 * GB
    pagefile_max: int = 48 * GIB
    hard_free: int = 200 * MB
    hard_samples: int = 2
    soft_free: int = GB
    soft_seconds: float = 10
    soft_window: float = 30
    case_seconds: float = 1200
    api_seconds: float = 5
    idle_seconds: float = 15


@dataclass(frozen=True)
class Sample:
    free_ram_bytes: int
    committed_bytes: int
    commit_limit_bytes: int
    monotonic: float
    timestamp: str
    physical_total_bytes: int = 32 * GIB

    def record(self, baseline):
        values = asdict(self)
        del values["monotonic"]
        values["elapsed_seconds"] = round(self.monotonic - baseline.monotonic, 3)
        values["commit_ratio"] = self.committed_bytes / self.commit_limit_bytes
        values["commit_ratio_of_start_limit"] = self.committed_bytes / baseline.commit_limit_bytes
        values["commit_limit_growth_bytes"] = self.commit_limit_bytes - baseline.commit_limit_bytes
        return values


class PerformanceInfo(ctypes.Structure):
    _fields_ = [("cb", ctypes.c_uint32)] + [
        (field, ctypes.c_size_t) for field in (
            "CommitTotal", "CommitLimit", "CommitPeak", "PhysicalTotal",
            "PhysicalAvailable", "SystemCache", "KernelTotal", "KernelPaged",
            "KernelNonpaged", "PageSize",
        )
    ] + [
        (field, ctypes.c_uint32) for field in ("HandleCount", "ProcessCount", "ThreadCount")
    ]


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def windows_reader():
    read = ctypes.WinDLL("psapi", use_last_error=True).GetPerformanceInfo
    read.argtypes = (ctypes.POINTER(PerformanceInfo), ctypes.c_uint32)
    read.restype = ctypes.c_int

    def sample():
        info = PerformanceInfo()
        size = ctypes.sizeof(info)
        if not read(ctypes.byref(info), size):
            raise ctypes.WinError(ctypes.get_last_error())
        if not info.CommitLimit or not info.PageSize:
            raise RuntimeError("Windows reported an invalid commit limit or page size.")
        return Sample(info.PhysicalAvailable * info.PageSize,
                      info.CommitTotal * info.PageSize, info.CommitLimit * info.PageSize,
                      time.monotonic(), utc_now(), info.PhysicalTotal * info.PageSize)

    return sample


class Rules:
    def __init__(self, baseline, limits):
        self.baseline = self.previous = baseline
        self.limits = limits
        self.low_count = 0
        self.low_intervals = deque()
        self.low_seconds = 0.0

    def preflight(self):
        sample, limits = self.baseline, self.limits
        reasons = []
        if sample.free_ram_bytes < limits.preflight_free:
            reasons.append("preflight_free_ram")
        if sample.committed_bytes > limits.preflight_commit_ratio * sample.commit_limit_bytes:
            reasons.append("preflight_commit")
        return reasons

    def check(self, sample):
        limits, baseline = self.limits, self.baseline
        now = sample.monotonic
        if self.previous.free_ram_bytes < limits.soft_free:
            self.low_intervals.append((self.previous.monotonic, now))
        self.previous = sample
        cutoff = now - limits.soft_window
        while self.low_intervals and self.low_intervals[0][1] <= cutoff:
            self.low_intervals.popleft()
        self.low_seconds = sum(end - max(start, cutoff) for start, end in self.low_intervals)
        self.low_count = self.low_count + 1 if sample.free_ram_bytes < limits.hard_free else 0

        commit_cutoff = min(limits.hard_commit_ratio * sample.commit_limit_bytes,
                            sample.commit_limit_bytes - limits.commit_reserve)
        if sample.committed_bytes >= commit_cutoff:
            return "hard_commit"
        if sample.commit_limit_bytes > baseline.physical_total_bytes + limits.pagefile_max:
            return "hard_limit_growth"
        if self.low_count >= limits.hard_samples:
            return "hard_free_ram"
        if self.low_seconds >= limits.soft_seconds:
            return "soft_free_ram"
        if now - baseline.monotonic >= limits.case_seconds:
            return "case_timeout"
        return None


class Guard:
    def __init__(self, reader, emit, limits=Limits()):
        self.reader, self.emit, self.limits = reader, emit, limits
        self.baseline = self.latest = self.peak = reader()
        self.lowest = self.baseline.free_ram_bytes
        self.max_limit_growth = 0
        self.samples = 0
        self.abort = None
        self.triggered = Event()
        self.stopped = Event()
        self.rules = Rules(self.baseline, limits)
        self.thread = Thread(target=self._monitor, name="memguard", daemon=True)

    def _trip(self, rule, sample, **details):
        self.abort = dict(rule=rule, timestamp=utc_now(),
                          sample=sample.record(self.baseline), **details)
        self.triggered.set()
        self.emit("memguard_abort", **self.abort)

    def start(self):
        failures = self.rules.preflight()
        if failures:
            self._trip(failures[0], self.baseline, failed_rules=failures,
                       message="Close other apps to free RAM and reduce commit, then retry.")
            return False
        self.thread.start()
        return True

    def _monitor(self):
        next_sample = time.monotonic()
        while not self.stopped.is_set():
            try:
                sample = self.reader()
            except Exception as error:
                if not self.triggered.is_set():
                    self._trip("sample_error", self.latest, error=str(error))
                return
            self.latest = sample
            self.samples += 1
            self.lowest = min(self.lowest, sample.free_ram_bytes)
            self.max_limit_growth = max(self.max_limit_growth,
                                        sample.commit_limit_bytes - self.baseline.commit_limit_bytes)
            if sample.committed_bytes > self.peak.committed_bytes:
                self.peak = sample
            if not self.triggered.is_set():
                rule = self.rules.check(sample)
                if rule:
                    self._trip(rule, sample, soft_low_seconds=round(self.rules.low_seconds, 3),
                               consecutive_hard_low_samples=self.rules.low_count)
            next_sample = max(next_sample + self.limits.interval, time.monotonic())
            self.stopped.wait(max(0, next_sample - time.monotonic()))

    def close(self):
        self.stopped.set()
        if self.thread.ident is not None:
            self.thread.join()

    def record(self):
        return dict(baseline=self.baseline.record(self.baseline),
                    latest=self.latest.record(self.baseline), peak=self.peak.record(self.baseline),
                    lowest_free_ram_bytes=self.lowest,
                    max_commit_limit_growth_bytes=self.max_limit_growth, samples=self.samples,
                    limits=asdict(self.limits), abort=self.abort)


class GuardAbort(Exception):
    pass


def bounded_call(call, path, payload=None, *, timeout, abort=None):
    """Enforce a wall-clock deadline even if the socket read never returns."""
    result = []
    done = Event()

    def request():
        try:
            result.append((True, call(path, payload, timeout=timeout)))
        except Exception as error:
            result.append((False, error))
        finally:
            done.set()

    if abort is not None and abort.is_set():
        raise GuardAbort()
    deadline = time.monotonic() + timeout
    Thread(target=request, name=f"memguard-http:{path}", daemon=True).start()
    while True:
        if abort is not None and abort.is_set():
            raise GuardAbort()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"{path} exceeded its response deadline")
        if done.wait(min(remaining, 0.05) if abort is not None else remaining):
            if abort is not None and abort.is_set():
                raise GuardAbort()
            succeeded, value = result[0]
            if succeeded:
                return value
            raise value


def cancel_worker(call, stop_worker, prompt_id, emit, limits=Limits(), *, stop_after_idle=False):
    """Delete pending work before interrupting the running prompt and checking idle."""
    deadline = time.monotonic() + limits.idle_seconds
    outcome = {"started_at": utc_now(), "queue_idle": False, "worker_stopped": False}

    def request(path, payload=None):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Queue did not confirm idle before its deadline")
        return bounded_call(call, path, payload, timeout=min(limits.api_seconds, remaining))

    try:
        request("/queue", {"delete": [prompt_id]})
        request("/interrupt", {"prompt_id": prompt_id})
        while True:
            queue = request("/queue")
            if not (queue["queue_running"] or queue["queue_pending"]):
                outcome["queue_idle"] = True
                break
            time.sleep(max(0, min(limits.interval, deadline - time.monotonic())))
    except Exception as error:
        outcome["escalation_reason"] = str(error)
    else:
        if stop_after_idle:
            outcome["escalation_reason"] = stop_after_idle

    if "escalation_reason" in outcome:
        warning = dict(rule="worker_stop_required", timestamp=utc_now(),
                       reason=outcome["escalation_reason"])
        emit("memguard_warning", **warning)
        try:
            stop_worker()
            outcome["worker_stopped"] = True
        except Exception as error:
            outcome["stop_error"] = str(error)
            emit("memguard_warning", rule="worker_stop_failed", timestamp=utc_now(),
                 error=outcome["stop_error"])
    outcome["finished_at"] = utc_now()
    return outcome
