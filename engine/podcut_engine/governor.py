"""Resource governor: how hard the engine may push the Mac.

Modes: 'max' (use what it needs, ~10 GB peak when local AI models run), 'balanced', 'gentle'.
Whatever the mode, it watches free memory and other apps' CPU between work units and backs off when
the editor is using the Mac or memory runs low, so big jobs slow down instead of crashing anything."""
import os
import time

try:
    import psutil
except Exception:  # pragma: no cover
    psutil = None

GB = 1024 ** 3


class Governor:
    def __init__(self, mode="balanced", emit=None, pause_file=None):
        self.mode = mode if mode in ("max", "balanced", "gentle") else "balanced"
        self.emit = emit or (lambda *a, **k: None)
        self.pause_file = pause_file
        self.cpus = os.cpu_count() or 4
        self._last_warn = 0.0
        self._proc = psutil.Process() if psutil else None
        self._kids = {}
        self._busy, self._busy_at = False, 0.0

    def nice(self):
        return {"max": 0, "balanced": 5, "gentle": 12}[self.mode]

    def apply_nice(self):
        try:
            if self.nice():
                os.nice(self.nice())
        except Exception:
            pass

    def ffmpeg_threads(self):
        return {"max": 0, "balanced": max(2, self.cpus // 2), "gentle": 2}[self.mode]

    def available(self):
        return psutil.virtual_memory().available if psutil else 8 * GB

    def others_busy(self):
        """True when other apps use more than half the CPU (the editor is working on this Mac)."""
        if not psutil:
            return False
        if time.time() - self._busy_at < 2:  # several workers ask at once; one reading serves them all
            return self._busy
        self._busy_at = time.time()
        total = psutil.cpu_percent(interval=None)  # since the last reading, never blocks
        mine = 0.0
        try:
            mine = self._proc.cpu_percent(interval=None) / self.cpus
            for c in self._proc.children(recursive=True):
                c = self._kids.setdefault(c.pid, c)  # a new Process object always reads 0 first
                mine += c.cpu_percent(interval=None) / self.cpus
        except Exception:
            pass
        self._busy = (total - mine) > 50
        return self._busy

    def workers(self, wanted):
        base = {"max": min(3, max(1, self.cpus // 3)), "balanced": 2, "gentle": 1}[self.mode]
        avail = self.available()
        if avail < 1.5 * GB:
            base = 1
        elif avail < 3 * GB or self.others_busy():
            base = max(1, base - 1)
        return max(1, min(base, wanted))

    def can_load(self, need_bytes):
        """Before loading a big model: is there room? Warns the UI if not."""
        ok = self.available() > need_bytes + 1.0 * GB
        if not ok:
            self.emit("warning", code="memory_tight",
                      message="Memory is tight. Close Chrome or other heavy apps so the next step runs faster.")
        return ok

    def wait_if_paused(self):
        while self.pause_file and os.path.exists(self.pause_file):
            time.sleep(0.5)

    def checkpoint(self):
        """Call between work units: honours Pause, and waits out critical memory pressure."""
        self.wait_if_paused()
        avail = self.available()
        now = time.time()
        if avail < 0.7 * GB:
            self.emit("warning", code="memory_critical",
                      message="Mac is almost out of memory. PodCut paused until some is free.")
            t0 = time.time()
            while self.available() < 1.2 * GB and time.time() - t0 < 600:
                time.sleep(1.0)
        elif avail < 2 * GB and now - self._last_warn > 60:
            self._last_warn = now
            self.emit("warning", code="memory_tight",
                      message="Memory is tight. Close Chrome or other heavy apps so processing runs faster.")
        if self.mode == "gentle" or (self.mode == "balanced" and self.others_busy()):
            time.sleep(0.05)  # give the foreground app room
