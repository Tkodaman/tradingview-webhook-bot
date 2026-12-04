import json
import os
import threading

from services.engine.json_store import atomic_write_json, read_json, update_json


def test_atomic_write_and_read(tmp_path):
    p = str(tmp_path / "g.json")
    atomic_write_json(p, {"a": 1})
    assert read_json(p) == {"a": 1}
    assert not [f for f in os.listdir(tmp_path) if f.endswith(".tmp")]


def test_corrupt_file_treated_empty(tmp_path):
    p = tmp_path / "g.json"
    p.write_text("{bozuk", encoding="utf-8")
    update_json(str(p), lambda g: g.update(x=1))
    assert json.loads(p.read_text(encoding="utf-8")) == {"x": 1}


def test_mutate_false_skips_write(tmp_path):
    p = str(tmp_path / "g.json")
    atomic_write_json(p, {"a": 1})
    m = os.path.getmtime(p)
    update_json(p, lambda g: False)
    assert os.path.getmtime(p) == m


def test_concurrent_updates_lose_nothing(tmp_path):
    p = str(tmp_path / "g.json")

    def worker(i):
        for j in range(25):
            update_json(p, lambda g, k=f"k{i}_{j}": g.__setitem__(k, j))

    ts = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(read_json(p)) == 8 * 25


def test_failed_dump_keeps_old_file(tmp_path):
    p = str(tmp_path / "g.json")
    atomic_write_json(p, {"a": 1})
    try:
        atomic_write_json(p, {"bad": object()})
    except TypeError:
        pass
    assert read_json(p) == {"a": 1}
    assert not [f for f in os.listdir(tmp_path) if f.endswith(".tmp")]
