"""Append live samples and atomically replace completed CSV report snapshots."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from hardware_testing.data.csv_report import (
    CSVLine,
    CSVReport,
    META_DATA_TITLE,
    RESULTS_OVERVIEW_TITLE,
)


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as output:
            temporary = Path(output.name)
            output.write(text)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def save_report_atomically(report: CSVReport, path: Path) -> None:
    """Keep the previous CSV intact if serialization or snapshot writing fails."""
    _atomic_write_text(path, str(report) + "\n")


class IncrementalCSVWriter:
    """Append samples during a run, then publish the canonical report on exit.

    Live files contain metadata and completed samples, without preallocated empty
    rows. Their overview remains pending until finish(). Each append is closed
    before returning, so process interruption preserves the previously written
    prefix. Power loss may still lose recently buffered appends.
    """

    def __init__(self, report: CSVReport, path: Path) -> None:
        """Start a live CSV with the report metadata and pending overview."""
        self._report = report
        self._path = path
        self._section: str | None = None
        sections = [report[META_DATA_TITLE], report[RESULTS_OVERVIEW_TITLE]]
        columns = (
            max(line.num_data_points for s in report._sections for line in s.lines) + 2
        )
        _atomic_write_text(
            path,
            ",".join(["copy"] * columns)
            + "\n"
            + "\n".join(str(section) for section in sections)
            + "\n",
        )

    def __call__(self, section: str, line: CSVLine) -> None:
        """Append one sample without serializing or scanning the whole report."""
        text = ""
        if section != self._section:
            if self._section is not None:
                text += f"{line.timestamp},{self._section}_END\n"
            text += (
                f"{line.timestamp},{'_' * (len(section) + len('_START'))}\n"
                f"{line.timestamp},{section}_START\n"
            )
        text += str(line) + "\n"
        with self._path.open("a", encoding="utf-8") as output:
            output.write(text)
        self._section = section

    def finish(self) -> None:
        """Publish all stored samples, section results and untested rows atomically."""
        self._report._refresh_results_overview_values()
        save_report_atomically(self._report, self._path)
