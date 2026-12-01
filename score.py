import argparse
import json
import re
from collections import Counter
from pathlib import Path
import yaml

TRUTH = Path(__file__).resolve().parent / "testsite" / "ground_truth.yaml"
OUTCOMES = {  # (expected, verdict) -> outcome; a verdict of None is an unanswered question
    ("fail", "fail"): "found", ("fail", "pass"): "missed", ("fail", "unsure"): "unsure planted",
    ("fail", None): "unanswered planted", ("pass", "fail"): "false alarm", ("pass", "pass"): "passed",
    ("pass", "unsure"): "unsure clean", ("pass", None): "unanswered clean",
    ("unsure", "unsure"): "passed", ("unsure", "pass"): "guessed", ("unsure", "fail"): "false alarm",
    ("unsure", None): "unanswered clean",
}

def parse_args():
    parser = argparse.ArgumentParser(description="Score agent runs against the test site's ground truth: per skill, "
                                                 "the planted problems found and the false alarms on clean items.")
    parser.add_argument("runs", nargs="+", type=Path,
                        help="files written by specialists.py --save, or fleet reports (reports/fleet_*.json)")
    parser.add_argument("--truth", type=Path, default=TRUTH, help=f"the expected answers (default {TRUTH.name})")
    parser.add_argument("--details", action="store_true", help="list every miss, false alarm and unsure answer")
    return parser.parse_args()

def match_fields(entry):
    return {field: value for field, value in entry.items() if field not in ("expected", "note")}

def matches(entry, shown):
    for field, want in match_fields(entry).items():
        have = shown.get(field)
        if isinstance(want, str) and want.endswith("..."):
            if not isinstance(have, str) or not have.startswith(want[:-3]):
                return False
        elif have != want:
            return False
    return True

def truth_for(entries, shown):
    # the entry that picks out this question; the one naming the most fields, if several do
    found = [entry for entry in entries if matches(entry, shown)]
    if not found:
        return None
    most = max(len(match_fields(entry)) for entry in found)
    best = [entry for entry in found if len(match_fields(entry)) == most]
    return best[0] if len(best) == 1 else "ambiguous"

def natural(item_id):
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", item_id or "")]

def questions_of(data):
    # by (page, skill, what was shown): the verdict, the first answer when a page asks the same question twice
    if "answers" in data:  # specialists.py --save
        rows = [(a["item"], data["url"], a["skill"], a["shown"], a["verdict"]) for a in data["answers"]]
        rows += [(u["item"], data["url"], u["skill"], u["shown"], None) for u in data["unanswered"]]
        rows.sort(key=lambda row: natural(row[0]))
    else:  # a fleet report
        rows = [(item["id"], page, item["criterion"], item["facts"], item["worker_verdict"])
                for item in data["items"] for page in item["pages"]]
    questions = {}
    for _, page, skill, shown, verdict in rows:
        key = (page, skill, json.dumps(shown, sort_keys=True, ensure_ascii=False))
        if questions.get(key, (None, None))[1] is None:
            questions[key] = (shown, verdict)
    return questions

def describe(data):
    # (the model, as runs of it are added up; which agents; minutes of model time; requests)
    if "answers" in data:
        model, agents, runs = f"{data['model']}{'' if data['think'] else ' no-think'}", data["agent"], data["runs"]
    else:
        model, agents, runs = f"{data['worker_model']} (fleet)", "all", data["agent_runs"]
    return (model, agents, sum(run.get("model_s") or 0 for run in runs) / 60,
            sum(run.get("llm_requests") or 0 for run in runs))

def score(data, truth):
    counts, details, problems = {}, [], []
    asked, pages = set(), set()
    for (page, skill, _), (shown, verdict) in questions_of(data).items():
        pages.add(page)
        entries = truth.get(page, {}).get(skill)
        if entries is None:
            continue  # no ground truth for this page or skill
        entry = truth_for(entries, shown)
        if entry is None or entry == "ambiguous":
            problems.append(f"{'no' if entry is None else 'more than one'} ground truth for {page} {skill} {shown}")
            continue
        asked.add(id(entry))
        if entry["expected"] == "skip":
            continue
        outcome = OUTCOMES[(entry["expected"], verdict)]
        counts.setdefault(skill, Counter())[outcome] += 1
        if outcome not in ("found", "passed"):
            details.append((skill, outcome, match_fields(entry), entry.get("note")))
    for page, skills in truth.items():
        for skill, entries in skills.items():
            if page not in pages or skill not in counts or skill == "not-reachable":
                continue  # not a page or skill this run was asked about
            for entry in entries:
                if entry["expected"] == "fail" and id(entry) not in asked:
                    counts[skill]["not asked"] += 1
                    details.append((skill, "not asked", match_fields(entry), entry.get("note")))
    return counts, details, problems

PLANTED = ("found", "missed", "unsure planted", "unanswered planted", "not asked")
CLEAN = ("passed", "false alarm", "guessed", "unsure clean", "unanswered clean")

def row(name, count):
    return (f"{name:32}{count['found']:>4}/{sum(count[o] for o in PLANTED):<3}"
            f"{count['false alarm']:>9}/{sum(count[o] for o in CLEAN):<4}"
            f"{count['guessed']:>9}{count['unsure planted'] + count['unsure clean']:>8}"
            f"{count['unanswered planted'] + count['unanswered clean']:>12}{count['not asked']:>11}")

def main():
    args = parse_args()
    truth = yaml.safe_load(args.truth.read_text(encoding="utf-8"))["pages"]
    order = list(dict.fromkeys(skill for skills in truth.values() for skill in skills if skill != "not-reachable"))
    unreachable = [entry for skills in truth.values() for entry in skills.get("not-reachable", [])]
    header = f"{'':32}{'found':>8}{'false alarms':>14}{'guessed':>9}{'unsure':>8}{'unanswered':>12}{'not asked':>11}"
    by_model = {}
    for path in args.runs:
        data = json.loads(path.read_text(encoding="utf-8"))
        counts, details, problems = score(data, truth)
        total = sum(counts.values(), Counter())
        model, agents, minutes, requests = describe(data)
        print(f"\n====={model}, {agents} agent(s), {path.name}: {minutes:.0f} min of model time, "
              f"{requests} requests=====\n{header}")
        for skill in sorted(counts, key=lambda skill: order.index(skill) if skill in order else len(order)):
            print(row(skill, counts[skill]))
        print(row("total", total))
        for problem in problems:
            print(f"  ! {problem}")
        if args.details:
            for skill, outcome, fields, note in details:
                print(f"  {outcome:18} {skill:16} {json.dumps(fields, ensure_ascii=False)}"
                      + (f"  ({note})" if note else ""))
        added = by_model.setdefault(model, [Counter(), 0.0, []])
        added[0].update(total)
        added[1] += minutes
        added[2].append(agents)
    if len(args.runs) > 1:
        print(f"\n=====By model, its runs added up=====\n{header}   minutes  runs")
        for model, (total, minutes, agents) in by_model.items():
            print(f"{row(model[:31], total)}{minutes:>9.0f}  {', '.join(agents)}")
    if unreachable:
        print(f"\nNot counted: {len(unreachable)} planted problem(s) no tool shows a model: "
              + "; ".join(entry["problem"] for entry in unreachable))

if __name__ == "__main__":
    main()
