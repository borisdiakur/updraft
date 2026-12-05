"""Plain-text diagnostic log, kept apart from the X-Plane log."""

import time
from pathlib import Path


class DiagnosticLog:
    def __init__(self, filename):
        self.path = Path(__file__).with_name(filename)
        self.file = None

    def write(self, seconds, message):
        """Append one line; logging must never break the plugin."""
        try:
            if self.file is None:
                self.file = self.path.open(
                    mode="w",
                    encoding="utf-8",
                )
                self.file.write(
                    "# Updraft thermal stability log, started "
                    f"{time.strftime('%Y-%m-%d %H:%M:%S')}\n"
                )

            self.file.write(f"[{seconds:8.1f}s] {message}\n")
            self.file.flush()
        except OSError:
            self.file = None
