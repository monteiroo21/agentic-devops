from collections import Counter
from common import IMPACTS
from site_file import AXE_TAGS, Result, axe_tags

TOOL_SOURCES = {"checker", "axe"}  # the static checks' findings; any other source is a model
PROBLEMS = ("error", "warning")  # needs-review is undecided, info a notice

def found_by(finding):
    return "tool" if finding.source in TOOL_SOURCES else "model"

def at_least(impact, level):
    return impact in IMPACTS and IMPACTS.index(impact) <= IMPACTS.index(level)

def priorities(site, plan):
    found = {persona["id"]: persona["priority"] for persona in site["personas"]}
    found.update({entry["id"]: site["added_personas"] for entry in plan.get("added_personas", [])})
    return found

def critical_for(plan):
    by_area = {}
    for entry in plan["matrix"]:
        for use in entry["areas"]:
            if use["critical"]:
                by_area.setdefault(use["area"], []).append(entry["persona"])
    return by_area

def matches(rule, finding, personas, priority):
    return ((rule.impact is None or at_least(finding.impact, rule.impact))
            and (rule.found_by is None or rule.found_by == found_by(finding))
            and (rule.persona is None or any(priority.get(persona) == rule.persona for persona in personas)))

def required_tags(site):
    return axe_tags(site["accessibility"]["required"]) if site.get("accessibility") else None

def preferred_only(finding, required):
    levels = [tag for tag in getattr(finding, "wcag", None) or [] if tag in AXE_TAGS.values()]
    return bool(required and levels) and not any(tag in required for tag in levels)

def fails(finding, rules, areas, critical, priority, required):
    personas = {persona for area in areas for persona in critical.get(area, [])}
    return (finding.severity in PROBLEMS and not preferred_only(finding, required)
            and any(matches(rule, finding, personas, priority) for rule in rules))

def page_areas(plan):
    areas_of = {}
    for area in plan["areas"]:
        for page_id in area["pages"]:
            areas_of.setdefault(page_id, []).append(area["name"])
    return areas_of

def first_fail(findings, site, plan, page_id):
    rules = Result.model_validate(site["result"]).fail_when
    areas, critical, priority = page_areas(plan).get(page_id, []), critical_for(plan), priorities(site, plan)
    return next((finding for finding in findings
                 if fails(finding, rules, areas, critical, priority, required_tags(site))), None)

def judge_run(findings, state, pages, page_ids):
    # marks each finding with its areas and whether it fails the run; returns the result, why, and the view by persona
    plan, site, error = state.get("plan"), state.get("site"), state.get("error")
    if plan is None or site is None or error:
        return "ERROR", error or "the run stopped before it had a plan", []
    rules = Result.model_validate(site["result"]).fail_when
    areas_of, critical, priority = page_areas(plan), critical_for(plan), priorities(site, plan)
    required = required_tags(site)
    for finding in findings:
        finding.areas = sorted({name for url in finding.pages for name in areas_of.get(page_ids.get(url), [])})
        finding.preferred_only = preferred_only(finding, required)
        finding.fails_run = fails(finding, rules, finding.areas, critical, priority, required)
    problems = [finding for finding in findings if finding.severity in PROBLEMS]
    failing = [finding for finding in problems if finding.fails_run]
    if failing:
        result, why = "FAIL", f"{len(failing)} of the {len(problems)} problems match the site file's fail_when rules"
    elif problems:
        result, why = "WARNING", f"{len(problems)} problems, none of them matching the site file's fail_when rules"
    else:
        result, why = "PASS", "no problems found"
    preferred = sum(finding.preferred_only for finding in problems)
    if preferred:
        why += (f"; {preferred} of them are beyond the required level, {site['accessibility']['required']}, so they "
                "can only warn")
    if state.get("stopped"):
        why += "; the run stopped at the first one, as the site file asks, so the rest wasn't checked"

    areas = {area["name"]: area for area in plan["areas"]}
    who = {persona["id"]: persona["who"] for persona in site["personas"]}
    who.update({entry["id"]: entry["who"] for entry in plan.get("added_personas", [])})
    added = {entry["id"]: entry["why"] for entry in plan.get("added_personas", [])}
    by_persona = []
    for entry in plan["matrix"]:
        persona, rows = entry["persona"], []
        for use in entry["areas"]:
            here = [finding for finding in problems if use["area"] in finding.areas]
            rows.append({"area": use["area"], "critical": use["critical"], "why": use["why"],
                         "pages": [pages[page_id]["url"] for page_id in areas[use["area"]]["check"]],
                         "area_pages": len(areas[use["area"]]["pages"]),
                         "problems": len(here),
                         "by_impact": dict(Counter(finding.impact or "unrated" for finding in here)),
                         "fail_the_run": sum(finding.fails_run for finding in here)})
        by_persona.append({"persona": persona, "who": who.get(persona), "priority": priority.get(persona),
                           "added_because": added.get(persona), "areas": rows})
    return result, why, by_persona
