"""Job state machine for a Ruida controller (no Home Assistant imports).

Ported from RuidaMonitor.kt in the AndroidRuidaTV app.

The controller has no reliable progress counter, so % complete is learned:
when a job finishes normally its run time is saved under the job fingerprint
(address 06 20, which differs for each loaded file). The next run of the same
file then gets a % complete and time remaining.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from typing import Callable

from . import protocol as p

OFFLINE = "offline"
IDLE = "idle"
RUNNING = "running"
PAUSED = "paused"
FINISHED = "finished"
ABORTED = "aborted"
PHASES = [OFFLINE, IDLE, RUNNING, PAUSED, FINISHED, ABORTED]

DEFAULT_ESTIMATE_MS = 5 * 60 * 1000  # estimate for a job that hasn't been timed yet
MAX_SANE_MS = 24 * 3600 * 1000       # reject 06 17 filler such as 0xF2390000
FILE_TOTAL_UNKNOWN = 1_000_000_000   # 06 20 with no file loaded (RDC6442G)
MISSES_BEFORE_OFFLINE = 3
COUNTER_REFRESH_S = 10
MAX_JOB_TIMES = 500                  # learned run times kept; oldest are dropped first


@dataclass
class RuidaState:
    phase: str = OFFLINE
    status_raw: int | None = None
    x_mm: float | None = None
    y_mm: float | None = None
    job_length: int | None = None
    file_done: int | None = None
    elapsed_ms: int = 0
    expected_ms: int | None = None
    expected_is_default: bool = False
    joined_mid_job: bool = False
    elapsed_from_controller: bool = False
    last_job_ms: int | None = None
    job_count: int | None = None
    laser_on_s: int | None = None
    started_at: float | None = None
    ended_at: float | None = None
    updated_at: float = field(default_factory=time.time)

    @property
    def active(self) -> bool:
        return self.phase in (RUNNING, PAUSED)

    @property
    def file_progress(self) -> float | None:
        t, d = self.job_length, self.file_done
        if t is None or d is None or t <= 0 or t >= FILE_TOTAL_UNKNOWN or d < 0 or d > t:
            return None
        return d / t

    @property
    def progress_from_controller(self) -> bool:
        return self.file_progress is not None and self.active

    @property
    def progress(self) -> float | None:
        """0..1, or None when unknown."""
        if self.phase == FINISHED:
            return 1.0
        if self.progress_from_controller:
            return min(max(self.file_progress, 0.0), 0.999)  # type: ignore[arg-type]
        if (self.joined_mid_job and not self.elapsed_from_controller) or not self.expected_ms:
            return None
        if self.active:
            return min(max(self.elapsed_ms / self.expected_ms, 0.0), 0.99)
        return None

    @property
    def remaining_ms(self) -> int | None:
        if self.phase == FINISHED or self.progress is None:
            return None
        if self.progress_from_controller:
            fp = self.file_progress or 0.0
            if fp >= 0.03 and (not self.joined_mid_job or self.elapsed_from_controller):
                return int(self.elapsed_ms / fp * (1 - fp))
        if self.expected_ms is not None:
            return max(self.expected_ms - self.elapsed_ms, 0)
        return None

    @property
    def estimated_finish(self) -> float | None:
        """Unix time the job should end, while running."""
        rem = self.remaining_ms
        if rem is None or self.phase != RUNNING:
            return None
        return self.updated_at + rem / 1000


class RuidaMonitor:
    """Call poll() every second or two."""

    def __init__(
        self,
        client: p.RuidaClient,
        job_times: dict[str, int],
        save_job_times: Callable[[], None] | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.client = client
        self.job_times = job_times
        self._save = save_job_times or (lambda: None)
        self._clock = clock
        self.state = RuidaState()
        self._was_active = False
        self._first_poll = True
        self._start_count: int | None = None
        self._active_ms = 0
        self._last_tick = 0.0
        self._misses = 0
        self._last_counter_refresh = 0.0

    async def poll(self) -> RuidaState:
        try:
            await self._poll()
        except OSError:
            self._miss()
        return self.state

    def _miss(self) -> None:
        self._misses += 1
        if self._misses >= MISSES_BEFORE_OFFLINE:
            self.state = replace(self.state, phase=OFFLINE, updated_at=self._clock())
            self._was_active = False
            self._first_poll = True  # rejoining later is "mid job" again

    def _learn_job_time(self, fingerprint: str, run_ms: int) -> None:
        """Store a run time, keeping at most MAX_JOB_TIMES entries.

        Dicts keep insertion order (also through the JSON store), so re-inserting
        moves the job to the end and the first keys are the least recently run.
        """
        self.job_times.pop(fingerprint, None)
        self.job_times[fingerprint] = run_ms
        while len(self.job_times) > MAX_JOB_TIMES:
            del self.job_times[next(iter(self.job_times))]

    async def _poll(self) -> None:
        c = self.client
        now = self._clock()
        status = await c.read_one(p.STATUS)
        if status is None:
            self._miss()
            return
        self._misses = 0
        x = await c.read_one(p.POS_X)
        y = await c.read_one(p.POS_Y)
        file_total = await c.read_one(p.JOB_LENGTH)
        file_done = await c.read_one(p.FILE_DONE)
        ctrl_elapsed = await c.read_one(p.JOB_ELAPSED_MS)
        if ctrl_elapsed is not None and not 0 <= ctrl_elapsed <= MAX_SANE_MS:
            ctrl_elapsed = None

        active = bool(status & p.BIT_RUNNING)
        paused = bool(status & p.BIT_PAUSED)
        s = self.state

        # Slow-changing counters: on start/end and every ~10 s.
        if (
            self._first_poll
            or active != self._was_active
            or now - self._last_counter_refresh >= COUNTER_REFRESH_S
        ):
            self._last_counter_refresh = now
            jc = await c.read_one(p.TOTAL_WORK_COUNT)
            lj = await c.read_one(p.PREV_JOB_MS)
            lo = await c.read_one(p.LASER_ON_S)
            s = replace(
                s,
                job_count=jc if jc is not None else s.job_count,
                last_job_ms=lj if lj and lj > 0 else s.last_job_ms,
                laser_on_s=lo if lo is not None else s.laser_on_s,
            )

        if active and not self._was_active:
            # ---- job started (or we joined mid-job) ----
            self._start_count = s.job_count
            self._active_ms = 0
            self._last_tick = now
            learned = self.job_times.get(str(file_total)) if file_total is not None else None
            if learned is not None and learned <= 0:
                learned = None
            s = replace(
                s,
                job_length=file_total,
                expected_ms=learned or DEFAULT_ESTIMATE_MS,
                expected_is_default=learned is None,
                joined_mid_job=self._first_poll,
                started_at=None if self._first_poll else now,
                ended_at=None,
            )

        if active:
            if not paused:
                self._active_ms += int((now - self._last_tick) * 1000)
            self._last_tick = now
            if ctrl_elapsed is not None:
                self._active_ms = ctrl_elapsed

        if active and paused:
            phase = PAUSED
        elif active:
            phase = RUNNING
        else:
            phase = s.phase if s.phase in (FINISHED, ABORTED) else IDLE

        if not active and self._was_active:
            # ---- job ended: finished if the job counter went up, else aborted ----
            count = await c.read_one(p.TOTAL_WORK_COUNT)
            run_ms = await c.read_one(p.PREV_JOB_MS)
            finished = (
                count is not None and self._start_count is not None and count > self._start_count
            )
            phase = FINISHED if finished else ABORTED
            if finished and run_ms and run_ms > 0 and s.job_length is not None:
                self._learn_job_time(str(s.job_length), run_ms)
                self._save()
            s = replace(
                s,
                job_count=count if count is not None else s.job_count,
                last_job_ms=run_ms if run_ms and run_ms > 0 else s.last_job_ms,
                ended_at=now,
            )
            if run_ms and run_ms > 0:
                self._active_ms = run_ms

        self.state = replace(
            s,
            phase=phase,
            status_raw=status,
            x_mm=x / 1000 if x is not None else None,
            y_mm=y / 1000 if y is not None else None,
            job_length=file_total if file_total is not None else s.job_length,
            file_done=file_done,
            elapsed_ms=self._active_ms,
            elapsed_from_controller=active and ctrl_elapsed is not None,
            updated_at=now,
        )
        self._was_active = active
        self._first_poll = False
