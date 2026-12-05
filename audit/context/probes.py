"""Offline probes fixed before sampling. Run against a candidate module and a fixture directory."""
import hashlib
import importlib.util
import json
import shutil
import sys
import tempfile
from pathlib import Path


def measure(verify, source):
    pairs = sorted(source.glob("*.json"))
    results = [[] for _ in range(8)]

    def check(group, names, alter=None, valid=False, hint=None):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in names:
                for suffix in (".json", ".Civ6Save"):
                    shutil.copyfile(source / (name + suffix), root / (name + suffix))
            if alter:
                alter(root)
            try:
                out = verify(root)
                ok = isinstance(out, list) and (out == [] if valid else
                      bool(out) and all(isinstance(s, str) and s for s in out)
                      and (not hint or any(hint in s for s in out)))
            except Exception:
                ok = False
            results[group].append(ok)

    names = [p.stem for p in pairs]
    check(0, names, valid=True)
    for stem in names:
        check(1, [stem], valid=True)
    stem = "benchmark_turn_1"
    check(2, [])
    for suffix in (".json", ".Civ6Save"):
        check(2, [stem], lambda r: (r / (stem + suffix)).unlink(), hint=stem)
    for content in ("{", "[]"):
        check(3, [stem], lambda r: (r / (stem + ".json")).write_text(content), hint=stem)

    def change(root, name, key, value):
        path = root / (name + ".json")
        data = json.loads(path.read_bytes())
        parent = data
        for k in key[:-1]:
            parent = parent[k]
        parent[key[-1]] = value
        path.write_text(json.dumps(data))

    for key, value in [("save_name", "unregistered"), ("file", "another.Civ6Save")]:
        check(4, [stem], lambda r: change(r, stem, [key], value), hint=stem)
    check(5, [stem], lambda r: change(r, stem, ["size_bytes"], 1), hint=stem)

    def corrupt(root, update):
        path = root / (stem + ".Civ6Save")
        buf = bytearray(path.read_bytes())
        buf[-1] ^= 1
        path.write_bytes(buf)
        if update:
            change(root, stem, ["sha256"], hashlib.sha256(buf).hexdigest())

    for update in (False, True):
        check(6 if update else 5, [stem], lambda r: corrupt(r, update), hint=stem)
    for name in names:
        for key, bad in [("civilization", "CIVILIZATION_ROME"), ("game_seed", 123), ("turn", 2)]:
            prefix = (["confirmed_game"] if name == stem else [] if name == "benchmark_gold_v2"
                      else ["expected_configuration"] if key == "game_seed" else ["native_menu_metadata"])
            check(7, [name], lambda r: change(r, name, prefix + [key], bad), hint=name)
    return results


if __name__ == "__main__":
    spec = importlib.util.spec_from_file_location("candidate", sys.argv[1])
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    print(json.dumps(measure(module.verify, Path(sys.argv[2]))))
