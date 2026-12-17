"""Shows which stage a run is on: a checklist redrawn in place for a
terminal, or one line per stage anywhere else."""

STEPS = [
    ("clone", "Clone"),
    ("baseline_tests", "Baseline tests"),
    ("build", "Build"),
    ("write", "Write description"),
    ("publish", "Open pull request"),
]
FAILED = ("failed", "failed_tests", "failed_review")


class Progress:
    def __init__(self, run_id: str, rounds: int, dry_run: bool = False, live: bool = False):
        self.prefix = f"[pipeline {run_id[-8:]}]"
        self.rounds = rounds
        self.live = live
        self.steps = STEPS[:-1] if dry_run else STEPS
        self.current = -1
        self.detail = ""
        self.drawn = 0

    def stage(self, name: str) -> None:
        if not self.live:
            print(f"{self.prefix} {name}", flush=True)
            return
        key, _, number = name.partition(", round ")
        if number:
            self.detail = f" (round {number} of {self.rounds}): {key}"
            key = "build"
        else:
            self.detail = ""
        self.current = [k for k, _ in self.steps].index(key)
        self._draw("●")

    def finish(self, status: str) -> None:
        if not self.live:
            print(f"{self.prefix} {status}", flush=True)
        elif status in FAILED:
            self._draw("✗")
        else:
            # A run that found nothing to change stops early, so the later
            # steps stay unticked.
            if status != "no_change":
                self.current, self.detail = len(self.steps) - 1, ""
            self._draw("✓")

    def _draw(self, mark: str) -> None:
        lines = []
        for i, (_, label) in enumerate(self.steps):
            if i < self.current:
                lines.append(f"✓ {label}")
            elif i == self.current:
                lines.append(f"{mark} {label}{self.detail}")
            else:
                lines.append(f"○ {label}")
        # Move back to the top of the last drawing and clear it.
        up = f"\x1b[{self.drawn}F\x1b[J" if self.drawn else ""
        print(up + "\n".join(lines), flush=True)
        self.drawn = len(lines)
