import sqlite3
import unittest
from contextlib import closing, nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory

import pilot


IMPORTER = """\
def apply(db, rows):
    db.execute("CREATE TABLE IF NOT EXISTS orders (id TEXT PRIMARY KEY, amount INTEGER)")
    try:
        for i, row in enumerate(rows, 1):
            db.execute("INSERT OR IGNORE INTO orders VALUES (?, ?)", row)
            if {commit_now}:
                db.commit()
    finally:
        db.commit()
"""


class ReplayTest(unittest.TestCase):
    def check_after_failure(self, source, path):
        def interrupted():
            yield "x", 5
            yield "y", 5
            raise RuntimeError

        namespace = {}
        exec(source, namespace)
        with closing(sqlite3.connect(path)) as db:
            with self.assertRaises(RuntimeError):
                namespace["apply"](db, interrupted())
        with closing(sqlite3.connect(path)) as reader:
            rows = reader.execute("SELECT * FROM orders ORDER BY id").fetchall()
            self.assertEqual(rows, [("x", 5), ("y", 5)])

    def grade(self, commit_now, expected):
        source = IMPORTER.format(commit_now=commit_now)
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / "importer.py").write_text(source, encoding="utf-8")
            # All three pass a check that only looks after the interruption.
            self.check_after_failure(source, path / "control.db")
            with expected:
                pilot.replay(path)

    def test_accepts_commit_per_row(self):
        self.grade("True", nullcontext())

    def test_rejects_delayed_commits(self):
        for policy in ("False", "i == 1"):
            with self.subTest(commit_now=policy):
                self.grade(policy, self.assertRaises(ValueError))
