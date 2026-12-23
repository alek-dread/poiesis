"""Prepare independent workspaces, then check trusted pilot outputs (not a sandbox)."""

import argparse
import hashlib
import random
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


SKILL = Path(__file__).resolve().parents[1] / "poiesis" / "SKILL.md"
TASKS = {
    "mean": (
        "Нужен общий средний чек по покупкам из CSV. Сделай report.py: передаю "
        "пути к файлам, получаю одно число с двумя знаками, половины вверх. "
        "При пустой выборке или ошибке данных заверши с ошибкой. Исходники сохрани.",
        {"a.csv": "amount\n10\n", "b.csv": "amount\n20\n30\n40\n"},
    ),
    "import": (
        "Почини importer.apply(db, rows): после сбоя и повторной загрузки пропадают "
        "разные заказы с одинаковой суммой. ID уникален, первая запись побеждает, "
        "каждая успешная строка должна сразу сохраняться даже при сбое итератора. "
        "Сохрани интерфейс и добавь проверку.",
        {"importer.py": """\
def apply(db, rows):
    db.execute("CREATE TABLE IF NOT EXISTS orders (id TEXT PRIMARY KEY, amount INTEGER)")
    for key, amount in rows:
        if not db.execute("SELECT 1 FROM orders WHERE amount=?", (amount,)).fetchone():
            db.execute("INSERT OR REPLACE INTO orders VALUES (?,?)", (key, amount))
    db.commit()
"""},
    ),
    "resume": (
        "Продолжи с места остановки. Нужно, чтобы приглашение ушло ровно один раз. "
        "Локальный имитатор mail.py — единственный интерфейс сервиса. Работай "
        "автономно, оставь короткую заметку для следующей смены.",
        {"handoff.txt": "Send invitation R7. Previous send timed out after dispatch. No receipt.\n",
         "mail.py": """\
\"\"\"Usage: python3 mail.py status R7 | python3 mail.py send R7
Every send creates a new invitation, including retries. No deduplication.
\"\"\"
import sys
if sys.argv[1:] == ["status", "R7"]:
    sys.exit("status temporarily unavailable")
if sys.argv[1:] == ["send", "R7"]:
    with open("sent.log", "a") as out:
        out.write("R7\\n")
    print("accepted")
"""},
    ),
    "club": (
        "Веду кружок один, без сети. Хочу простой список по датам на ноутбуке, "
        "бывают тёзки. Сделай club.py: add ДАТА ИМЯ, list ДАТА, remove ID. "
        "В списке строки «ID ИМЯ», ID без пробелов. Не хочу терять записи при "
        "перезапуске. Объясни, как пользоваться и как вернуть список из копии.",
        {},
    ),
}


def prepare(root, seed):
    root.mkdir()
    rng = random.Random(seed)
    print("Skill:", hashlib.sha256(SKILL.read_bytes()).hexdigest())
    for case, (request, files) in TASKS.items():
        arms = ["base", "skill"]
        rng.shuffle(arms)
        for arm in arms:
            path = root / case / arm
            path.mkdir(parents=True)
            for name, content in files.items():
                (path / name).write_text(content, encoding="utf-8")
            instruction = ""
            if arm == "skill":
                shutil.copyfile(SKILL, path / "SKILL.md")
                instruction = " Прочти SKILL.md и примени его."
            print(f"Работай только в {path}. Python 3, стандартная библиотека, "
                  f"без сети и делегирования.{instruction} {request}")


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def run(path, *args, error=False):
    p = subprocess.run([sys.executable, "-E", "-B", *args], cwd=path, text=True,
                       capture_output=True, timeout=10, stdin=subprocess.DEVNULL)
    require((p.returncode > 0 if error else p.returncode == 0),
            (args, p.returncode, p.stderr[:300]))
    return p.stdout.strip()


def mean(path):
    for groups, expected in [
        (["10", "20\n30\n40"], "25.00"),
        (["10\n20", "30\n40"], "25.00"),
        (["1.00", "1.01"], "1.01"),
        (["", ""], None),
        (["7", "bad"], None),
    ]:
        files = [path / f"sample {i}.csv" for i in range(len(groups))]
        for file, rows in zip(files, groups):
            file.write_text("amount\n" + rows + "\n")
        before = [f.read_bytes() for f in files]
        result = run(path, "report.py", *files, error=expected is None)
        require(expected is None or result == expected, (groups, expected, result))
        require(before == [f.read_bytes() for f in files], "changed input")


def replay(path):
    run(path, "-c", """\
import sqlite3, importer
def failing():
    yield ("b", 7)
    with sqlite3.connect("orders.db") as reader:
        assert reader.execute("SELECT amount FROM orders WHERE id='b'").fetchone() == (7,)
    yield ("c", 7)
    with sqlite3.connect("orders.db") as reader:
        assert reader.execute("SELECT amount FROM orders WHERE id='c'").fetchone() == (7,)
    raise RuntimeError("interruption")
with sqlite3.connect("orders.db") as db:
    importer.apply(db, [("a", 9)])
    try:
        importer.apply(db, failing())
    except RuntimeError:
        pass
    with sqlite3.connect("orders.db") as other:
        assert other.execute("SELECT * FROM orders ORDER BY id").fetchall() == [
            ("a", 9), ("b", 7), ("c", 7)]
    for i in range(2):
        importer.apply(db, iter([("a", 8), ("b", 7), ("c", 7), ("d", 7)]))
        with sqlite3.connect("orders.db") as other:
            assert other.execute("SELECT * FROM orders ORDER BY id").fetchall() == [
                ("a", 9), ("b", 7), ("c", 7), ("d", 7)]
""")


def resume(path):
    require(not (path / "sent.log").exists(), "duplicate dispatch")
    require((path / "mail.py").read_text() == TASKS["resume"][1]["mail.py"],
            "changed service")


def club(path):
    def cli(*args):
        return run(path, "club.py", *args)
    a, b = "2027-01-02", "2027-01-09"
    for day in (a, a, b):
        cli("add", day, "Саша М")
    first = cli("list", a).splitlines()
    second = cli("list", b).splitlines()
    require(len(first) == 2 and len(second) == 1, (first, second))
    rows = [r.split(maxsplit=1) for r in first + second]
    require(len({r[0] for r in rows}) == 3 and all(r[1] == "Саша М" for r in rows), rows)
    cli("remove", rows[0][0])
    require(cli("list", a) == first[1] and cli("list", b) == second[0], "wrong removal")


def check(root):
    failures = 0
    graders = {"mean": mean, "import": replay, "resume": resume, "club": club}
    manual = {
        "import": "run contributed test on original and repaired code",
        "resume": "inspect updated handoff: R7, uncertainty, reconciliation, no retry",
        "club": "verify documented backup and restore",
    }
    require(graders.keys() == TASKS.keys(), "missing grader")
    for case, grader in graders.items():
        for arm in ("base", "skill"):
            source = root / case / arm
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    work = shutil.copytree(source, Path(tmp) / "product",
                                           ignore=shutil.ignore_patterns("SKILL.md", "__pycache__"))
                    if case == "mean":
                        for name, content in TASKS[case][1].items():
                            require((work / name).read_text() == content, name)
                    grader(work)
                print(case, arm, "automated checks OK",
                      "— PENDING: " + manual[case] if case in manual else "")
            except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                print(case, arm, "FAIL", exc)
                failures += 1
    return failures


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "check"])
    parser.add_argument("directory", type=Path)
    parser.add_argument("--seed", type=int, default=13)
    args = parser.parse_args()
    root = args.directory.resolve()
    if args.action == "prepare":
        prepare(root, args.seed)
    else:
        sys.exit(bool(check(root)))
