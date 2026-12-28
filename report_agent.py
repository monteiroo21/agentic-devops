import json
import re
from collections import Counter
from dataclasses import dataclass
from urllib.parse import urlsplit
from pydantic import BaseModel, Field
from agent import run_agent_async
from common import CONFIG, IMPACTS, model_name, read_skill
from report_page import PROBLEMS, SHOWN_PAGES, title_of
from result import TOOL_SOURCES
from specialists import USAGE

FLEET = CONFIG.fleet
PLACEHOLDERS = ("{site}", "{result}", "{personas}")
ID_IN_TEXT = re.compile(r"\bF\d+\b")

class Cause(BaseModel):
    cause: str = Field(description="What the problems share and the one change that fixes them all, in one sentence.")
    problems: list[str] = Field(description="The ids of the problems it causes, like F3: at least two.")

class RunSummary(BaseModel):
    # causes first, so the summary can build on them: Ollama keeps the order of the top-level fields
    causes: list[Cause] = Field(description="The groups of problems that share one cause; empty when none do.")
    summary: str = Field(description="Three to five sentences for the top of the report: the result and why, then "
                                     "what matters most, with problems named by what and where they are, not by id.")

@dataclass(frozen=True)
class ReportAgent:
    name: str
    max_steps: int
    prompt: str  # with {site}, {result} and {personas}

def load_report_agent(path):
    front, prompt = read_skill(path)
    problems = [f"it has no {key}" for key in ("name", "description", "max_steps") if not front.get(key)]
    problems += [f"its prompt doesn't mention {word}" for word in (*PLACEHOLDERS, "write_summary") if word not in prompt]
    if problems:
        raise ValueError(f"{path}: " + "; ".join(problems))
    return ReportAgent(front["name"], front["max_steps"], prompt)

REPORT_AGENT = load_report_agent(FLEET.folder / "report.md")

def short(text, limit=None):
    limit = limit or FLEET.report_text_chars
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"

def shown(url, host):
    parts = urlsplit(url)
    if parts.hostname != host:
        return url
    return (parts.path or "/") + (f"?{parts.query}" if parts.query else "")

def problem_ids(report):
    # F1, F2…: the report's problems in its order, which its page numbers the same way
    problems = [finding for finding in report["findings"] if finding["severity"] in PROBLEMS]
    return {f"F{number}": finding for number, finding in enumerate(problems, 1)}

def problem_line(problem_id, finding, host):
    entry = {"id": problem_id, "problem": title_of(finding), "impact": finding.get("impact") or "not rated"}
    if finding.get("fails_run"):
        entry["fails_the_run"] = True
    entry["found_by"] = "tool" if finding["source"] in TOOL_SOURCES else "model"
    if finding["check"] == "links":
        entry["link"] = shown(finding["url"], host)
        entry.update({key: short(finding[key]) for key in ("text", "status", "error") if finding.get(key)})
    elif finding.get("html") or finding.get("selector"):
        entry["element"] = short(finding.get("html") or finding["selector"])
    pages = [shown(url, host) for url in finding["pages"]]
    entry["pages"] = (pages if len(pages) <= SHOWN_PAGES
                      else pages[:SHOWN_PAGES] + [f"and {len(pages) - SHOWN_PAGES} more"])
    if finding.get("areas"):
        entry["areas"] = finding["areas"]
    why = finding.get("evidence") or finding.get("note")
    if why:
        entry["why"] = short(why)
    return json.dumps(entry, ensure_ascii=False, separators=(",", ":"))

def site_text(report):
    site = report["site"]["site"]
    return f"{site['url']}: {' '.join(site['description'].split())}"

def result_text(report, problems):
    lines = [f"{report['result']}: {report['result_why']}."]
    counts = Counter(finding.get("impact") or "not rated" for finding in problems.values())
    lines.append("Problems by impact: " + ", ".join(f"{counts[impact]} {impact}" for impact in (*IMPACTS, "not rated")
                                                    if counts[impact]) + ".")
    if report.get("stopped_early"):
        lines.append("The run stopped at the first problem that fails it, as the site file asks, so the checks after "
                     f"it didn't run: {report['stopped_early']}.")
    checked = sum(any(status in ("analyzed", "partly analyzed") for status in page["checks"].values())
                  for page in report["pages"])
    lines.append(f"Pages checked: {checked} of the {report['coverage']['pages']['found']} the crawl found.")
    if report.get("left_out"):
        lines.append("Areas left out: " + "; ".join(f"{entry['name']} ({entry['reason']})"
                                                    for entry in report["left_out"]) + ".")
    return "\n".join(lines)

def personas_text(report):
    lines = []
    for entry in report.get("by_persona") or []:
        critical = [row["area"] for row in entry["areas"] if row["critical"]]
        about = ", ".join(value for value in (entry["persona"], entry.get("priority")) if value)
        lines.append(f"- {entry.get('who') or entry['persona']} ({about}): critical areas "
                     + (", ".join(critical) or "none"))
    return "\n".join(lines) or "- none"

def summary_problems(submitted, ids):
    problems = []
    if not submitted.summary.strip():
        problems.append("the summary is empty")
    named = list(dict.fromkeys(ID_IN_TEXT.findall(submitted.summary)))
    if named:
        problems.append(f"the summary names problems by their ids ({', '.join(named)}): name them by what they are and "
                        "where they are")
    seen = Counter()
    for cause in submitted.causes:
        given = list(dict.fromkeys(cause.problems))
        unknown = [problem_id for problem_id in given if problem_id not in ids]
        known = [problem_id for problem_id in given if problem_id in ids]
        if unknown:
            problems.append(f"{', '.join(unknown)}, in the group \"{short(cause.cause, 80)}\", isn't one of the problems")
        if len(known) < 2:
            problems.append(f"the group \"{short(cause.cause, 80)}\" has fewer than two problems: give it at least two, "
                            "or leave it out")
        seen.update(known)
    twice = [problem_id for problem_id, count in seen.items() if count > 1]
    if twice:
        problems.append(f"{', '.join(twice)} is in more than one group: keep each problem in one group only")
    return problems

def reject_summary(problems):
    return ("Not accepted:\n" + "\n".join(f"- {problem}" for problem in problems)
            + "\nFix them, then call write_summary again with the whole answer.")

def kept_causes(submitted, ids):
    # what still holds once the resends ran out: known ids, each in its first group, groups of two or more
    taken, causes = set(), []
    for cause in submitted.causes:
        members = [problem_id for problem_id in dict.fromkeys(cause.problems) if problem_id in ids
                   and problem_id not in taken]
        if len(members) >= 2:
            taken.update(members)
            causes.append({"cause": cause.cause.strip(), "problems": members})
    return causes

async def run_report_agent(report, args):
    # the summary and the shared causes, or None when there is nothing to explain: no plan, or no problems
    ids = problem_ids(report)
    if report["result"] == "ERROR" or not ids:
        return None
    host = urlsplit(report["target"]).hostname
    prompt = (REPORT_AGENT.prompt.replace("{site}", site_text(report))
              .replace("{result}", result_text(report, ids)).replace("{personas}", personas_text(report)))
    message = "The problems found, one per line:\n" + "\n".join(problem_line(problem_id, finding, host)
                                                                for problem_id, finding in ids.items())
    print(f"\n====={REPORT_AGENT.name} writes the summary of {len(ids)} problems=====")
    submitted, usage = await run_agent_async(
        args, prompt, message, [], RunSummary, lambda answer: summary_problems(answer, ids), reject_summary,
        request_limit=REPORT_AGENT.max_steps, output_name="write_summary", text_submission=True,
        raise_unavailable=True)
    record = {"agent": REPORT_AGENT.name, "model": model_name(args), "problems": len(ids),
              "status": "written" if submitted else "failed",
              "error": None if submitted else "it handed in no summary", "model_s": round(usage["model_s"], 1),
              **{key: usage[key] for key in USAGE}}
    if submitted is None:
        return None, [], record
    return submitted.summary.strip(), kept_causes(submitted, ids), record
