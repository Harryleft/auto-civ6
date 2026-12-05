"""Recount the blinded evidence offline. Never import or run candidate code."""
import csv
import difflib
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent


def check():
    with (ROOT / "scores.tsv").open(encoding="utf-8") as f:
        published = {(r["experiment"], r["anonymous_id"]): r for r in csv.DictReader(f, delimiter="\t")}
    with (ROOT / "inventory.tsv").open(encoding="utf-8") as f:
        inventory = list(csv.DictReader(f, delimiter="\t"))
    totals = defaultdict(list)
    opened = Counter()
    with ZipFile(ROOT / "evidence.zip") as archive:
        def read(name):
            return json.loads(archive.read(name))

        for line in archive.read("git/preregistered.sha256").decode().splitlines():
            checksum, name = line.split()
            assert hashlib.sha256((ROOT / Path(name).name).read_bytes()).hexdigest() == checksum, name
        for experiment, suffix in (("json", ""), ("native", "2")):
            groups = read(f"mapping{suffix}.json")
            assert Counter(groups.values()) == {"A": 3, "B": 3, "C": 3}
            rows = read(f"blinded-scores{suffix}.json")
            assert len(rows) == 9 and {r["key"] for r in rows} == set(groups)
            for row in rows:
                key = row["key"]
                prefix = f"{experiment}/{key}"
                condition = groups[key]
                public = published[experiment, key]
                assert public["condition"] == condition
                transcript = read(f"{prefix}/transcript.json")
                visible = {p for event in transcript for p, _, _ in event.get("opened", [])}
                assert visible == set(filter(None, public["all_files_opened"].split(",")))
                opened.update((experiment, condition, p) for p in visible)
                if row.get("missing"):
                    assert not any(e.get("submitted") for e in transcript)
                    score = 0
                else:
                    assert transcript[-1]["submitted"] and row["exit"] == 0
                    source = archive.read(f"{prefix}/candidate.py").decode()
                    diff = "".join(difflib.unified_diff([], source.splitlines(True), "/dev/null",
                                                        "b/scripts/verify_bundled_saves.py"))
                    packet = read(f"{prefix}/blind-packet.json")
                    assert len(packet) == 2 and packet[1]["content"] == "Python compile: PASS\n" + diff
                    judge = read(f"{prefix}/judge.json")
                    assert judge["model"] == "deepseek-v4-pro" and row["judge"] == judge["response"]
                    assert len(row["cells"]) == 8 and all(row["cells"])
                    points = [int(all(group)) for group in row["cells"]]
                    assert points == row["probes"] and "".join(map(str, points)) == public["eight_probe_groups"]
                    score = sum(points) + sum(judge["response"][p] for p in ("read_only", "reuse"))
                assert score == row["score"] == int(public["total"])
                totals[experiment, condition].append(score)
    for file in inventory:
        for experiment in ("json", "native"):
            for c in "ABC":
                assert opened[experiment, c, file["path"]] == int(file[f"{experiment}_{c}_opens"])
    for (experiment, condition), values in totals.items():
        print(experiment, condition, sorted(values), "median", median(values))
    winner = "C"
    for c in "BA":
        if median(totals["native", c]) >= median(totals["native", winner]) + 2:
            winner = c
    return winner


if __name__ == "__main__":
    print("Selected condition", check())
