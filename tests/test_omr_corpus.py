import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import omr_corpus as oc  # noqa: E402


def row(n):
    return {"item": f"i{n}", "file": "a.pdf"}


def pid(n):
    return hashlib.sha1(f"i{n}/a.pdf".encode()).hexdigest()[:12]


def test_queue_reads_new_files_first_then_retries_failures():
    log = ([{"id": pid(0), "status": "failed: HTTPError"}, {"id": pid(1), "status": "kept"}]
           + [{"id": pid(2), "status": "failed: x"}] * oc.MAX_TRIES
           + [{"id": pid(3), "status": "failed: x"}, {"id": pid(3), "status": "kept"}])
    queue = oc.reading_queue([row(n) for n in range(5)], log)
    assert [p for p, _ in queue] == [pid(4), pid(0)]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
