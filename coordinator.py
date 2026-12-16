from urllib.parse import urlsplit
from pydantic import BaseModel, Field
from pydantic_ai import Tool
from agent import run_agent_async
from catalogue import STATIC_CHECKS
from common import CONFIG, read_prompt
from site_file import PERSONA_ID
from specialists import AGENTS
from tools.links import fetch_page_text

FLEET = CONFIG.fleet

class Area(BaseModel):
    name: str = Field(description="A short name for this part of the site, like Guided tours.")
    about: str = Field(description="What visitors come to this part of the site for, in one sentence.")
    pages: list[str] = Field(description="The ids of all its pages, like p3: every page of the site that serves "
                                         "this purpose.")
    check: list[str] = Field(description="The ids of the pages to check, among its pages: the few that best show what "
                                         "its pages are like.")

class AreaUse(BaseModel):
    area: str = Field(description="The area's name, as in areas.")
    critical: bool = Field(description="Whether the persona can't do what they came for if this area fails them, "
                                       "including when they can't get past it to reach the rest.")
    why: str = Field(description="Why it is or isn't critical for this persona, in one sentence.")

class PersonaAreas(BaseModel):
    persona: str = Field(description="The persona's id, like buyer, as the site file or added_personas gives it.")
    areas: list[AreaUse] = Field(description="Every area this persona uses: the ones they need, the ones they "
                                             "would read along the way, and the ones they pass through.")

class AddedPersona(BaseModel):
    id: str = Field(description="A short id for them, in lowercase letters and hyphens, like blog-reader.")
    who: str = Field(description="Who they are and what they come to the site for, in one sentence.")
    why: str = Field(description="The area none of the site file's personas use, which made you add them.")

class LeftOutArea(BaseModel):
    area: str = Field(description="One part of the site that won't be checked.")
    pages: list[str] = Field(description="The ids of all its pages, like p3.")
    why: str = Field(description="Why no persona uses it.")

class SkippedPage(BaseModel):
    page: str = Field(description="The page's id, like p3.")
    why: str = Field(description="Why this agent has nothing to check on it, in one sentence.")

class HandOff(BaseModel):
    agent: str = Field(description="The agent's name, like page-agent.")
    why: str = Field(description="Why it runs at this point in the order, in one sentence.")
    pages: list[str] = Field(description="The ids of the pages it checks, in the order it checks them (step 8): every "
                                         "page to check, but the ones in skipped.")
    skipped: list[SkippedPage] = Field([], description="The pages to check that this agent has nothing to check on, "
                                                       "each with why. Almost always empty.")

class SitePlan(BaseModel):
    areas: list[Area] = Field(description="The parts of the site to check.")
    matrix: list[PersonaAreas] = Field(description="Every persona, the site file's and the ones you added, with the "
                                                   "areas they use.")
    added_personas: list[AddedPersona] = Field(
        [], description="The personas you added. Empty if the site file's personas use every area that matters.")
    left_out: list[LeftOutArea] = Field(
        [], description="The parts of the site no persona uses, one entry each, with why. Empty if there are "
                        "none.")
    hand_offs: list[HandOff] = Field(description="One hand-off for each agent whose skills are in the categories the "
                                                 "site file asks to check, in the order the agents run (step 9): each "
                                                 "checks all its pages before the next one starts.")

def skills_for(agent_name, checks):
    # the agent's skills that check what the site file asks for
    return [name for name, skill in AGENTS[agent_name].skills.items() if skill.category in checks]

def repeated(values):
    return sorted({value for value in values if values.count(value) > 1})

def plan_problems(plan, site, page_ids):
    problems = []
    names = [area.name for area in plan.areas]
    if not plan.areas:
        problems.append("there are no areas: list the parts of the site to check")
    if repeated(names):
        problems.append(f"more than one area is named {', '.join(repeated(names))}: give each its own name")
    for name, pages in [*[(area.name, area.pages) for area in plan.areas],
                        *[(entry.area, entry.pages) for entry in plan.left_out]]:
        unknown = [page_id for page_id in pages if page_id not in page_ids]
        if unknown:
            problems.append(f"{name}: {', '.join(unknown)} isn't one of the pages listed")
        if not pages:
            problems.append(f"{name} has no pages: list the ones that belong to it")
    for area in plan.areas:
        outside = [page_id for page_id in area.check if page_id not in area.pages]
        if outside:
            problems.append(f"{area.name}: {', '.join(outside)} isn't one of its pages: pick the pages to check among "
                            "them")
        if not area.check:
            problems.append(f"{area.name} has no pages to check: pick them among its pages")
        elif len(set(area.check)) > site.pages_per_area:
            problems.append(f"{area.name} has {len(set(area.check))} pages to check, more than the "
                            f"{site.pages_per_area} an area may have: keep the ones that best show what its pages are "
                            "like")
    site_ids = [persona.id for persona in site.personas]
    added = [entry.id for entry in plan.added_personas]
    personas = site_ids + added
    rows = [entry.persona for entry in plan.matrix]
    problems += [f"added_personas repeats {persona!r}, an id the site file already has: give them another"
                 for persona in added if persona in site_ids]
    if repeated(added):
        problems.append(f"added_personas has {', '.join(repeated(added))} more than once: give each its own id")
    problems += [f"{persona!r} isn't a valid id: use lowercase letters, digits and hyphens, like blog-reader"
                 for persona in added if not PERSONA_ID.fullmatch(persona)]
    if repeated(rows):
        problems.append(f"the matrix has more than one row for {', '.join(repeated(rows))}: give each persona one")
    missing = [persona for persona in personas if persona not in rows]
    if missing:
        problems.append("the matrix has no row for " + ", ".join(missing)
                        + ": name each persona by its id, as the site file or added_personas gives it")
    problems += [f"the matrix has a row for {persona!r}, which is neither in the site file nor in added_personas"
                 for persona in rows if persona not in personas]
    for entry in plan.matrix:
        used = [use.area for use in entry.areas]
        unknown = [area for area in used if area not in names]
        if unknown:
            problems.append(f"{entry.persona}: {', '.join(unknown)} isn't one of the areas")
        if repeated(used):
            problems.append(f"{entry.persona} uses {', '.join(repeated(used))} more than once")
    used = {use.area for entry in plan.matrix for use in entry.areas}
    unused = [name for name in names if name not in used]
    if unused:
        problems.append(f"no persona uses {', '.join(unused)}: give each to the personas who would use it, even along "
                        "the way, like signing in to see an order; if none would, move it to left_out; add a persona "
                        "only for a part of the site that people come to on its own (step 6)")
    both = [entry.area for entry in plan.left_out if entry.area in names]
    if both:
        problems.append(f"{', '.join(both)} is both in areas and in left_out")
    placed = [page_id for area in [*plan.areas, *plan.left_out] for page_id in dict.fromkeys(area.pages)]
    if repeated(placed):
        problems.append(f"{', '.join(repeated(placed))} is in more than one area or left_out entry: give each page "
                        "one place")
    missing = [page_id for page_id in page_ids if page_id not in placed]
    if missing:
        problems.append(f"{', '.join(missing)} is in no area and not in left_out: put each page where it belongs")
    return problems + hand_off_problems(plan, site)

def hand_off_problems(plan, site):
    problems = []
    to_check = list(dict.fromkeys(page_id for area in plan.areas for page_id in area.check))
    needed = [name for name in AGENTS if skills_for(name, site.checks)]
    given = [hand_off.agent for hand_off in plan.hand_offs]
    problems += [f"hand_offs: {name!r} isn't an agent; they are {', '.join(AGENTS)}"
                 for name in dict.fromkeys(given) if name not in AGENTS]
    problems += [f"hand_offs: {name} checks nothing the site file asks for ({', '.join(site.checks)}): take its "
                 "hand-off out" for name in dict.fromkeys(given) if name in AGENTS and name not in needed]
    if repeated(given):
        problems.append(f"hand_offs has {', '.join(repeated(given))} more than once: give each agent one hand-off")
    missing = [name for name in needed if name not in given]
    if missing:
        problems.append(f"hand_offs has no hand-off for {', '.join(missing)}: give each agent whose skills the site "
                        "file asks for one hand-off, with every page to check")
    for hand_off in plan.hand_offs:
        if hand_off.agent not in needed:
            continue
        listed = hand_off.pages + [entry.page for entry in hand_off.skipped]
        outside = [page_id for page_id in dict.fromkeys(listed) if page_id not in to_check]
        if outside:
            problems.append(f"{hand_off.agent}: {', '.join(outside)} isn't one of the pages to check: give an agent "
                            "only pages that an area picks to check")
        if repeated(listed):
            problems.append(f"{hand_off.agent} has {', '.join(repeated(listed))} more than once in its pages and "
                            "skipped: list each page once")
        left = [page_id for page_id in to_check if page_id not in listed]
        if left:
            problems.append(f"{hand_off.agent}: {', '.join(left)} is neither in its pages nor in its skipped: give it "
                            "every page to check, and skip a page only when it has nothing to check there, with why")
    return problems

def reject(problems):
    return ("Plan not accepted:\n" + "\n".join(f"- {problem}" for problem in problems)
            + "\nFix them, then call submit_plan again.")

def settled(plan, site, page_ids):
    areas, placed = [], set()
    for area in plan.areas:
        if any(kept.name == area.name for kept in areas):
            continue
        pages = [page_id for page_id in dict.fromkeys(area.pages) if page_id in page_ids and page_id not in placed]
        check = [page_id for page_id in dict.fromkeys(area.check) if page_id in pages][:site.pages_per_area]
        if check:
            areas.append(area.model_copy(update={"pages": pages, "check": check}))
            placed.update(pages)
    left_out = []
    for entry in plan.left_out:
        pages = [page_id for page_id in dict.fromkeys(entry.pages) if page_id in page_ids and page_id not in placed]
        left_out.append(entry.model_copy(update={"pages": pages}))
        placed.update(pages)
    to_check = [page_id for area in areas for page_id in area.check]
    hand_offs = []
    for hand_off in plan.hand_offs:
        if (hand_off.agent not in AGENTS or not skills_for(hand_off.agent, site.checks)
                or any(kept.agent == hand_off.agent for kept in hand_offs)):
            continue
        pages = [page_id for page_id in dict.fromkeys(hand_off.pages) if page_id in to_check]
        skipped, seen = [], set(pages)
        for entry in hand_off.skipped:
            if entry.page in to_check and entry.page not in seen:
                skipped.append(entry)
                seen.add(entry.page)
        pages += [page_id for page_id in to_check if page_id not in seen]
        hand_offs.append(hand_off.model_copy(update={"pages": pages, "skipped": skipped}))
    hand_offs += [HandOff(agent=name, why="the orchestrator gave it no hand-off, so it checks every page, last",
                          pages=list(to_check))
                  for name in AGENTS if skills_for(name, site.checks) and all(kept.agent != name for kept in hand_offs)]
    names = {area.name for area in areas}
    matrix = []
    for entry in plan.matrix:
        uses = {}
        for use in entry.areas:
            if use.area in names and use.area not in uses:
                uses[use.area] = use
        matrix.append(entry.model_copy(update={"areas": list(uses.values())}))
    return plan.model_copy(update={"areas": areas, "matrix": matrix, "left_out": left_out, "hand_offs": hand_offs})

def tool_lines(agent):
    return "".join(f"\n  Its deterministic tool, for {static.check}: {static.tool} ({name}), which {static.description} "
                   f"When the site file asks to check {static.check}, it runs at the start of this agent's turn, on "
                   "every page it checks, and its results are facts that go into the report as they are."
                   for name, static in STATIC_CHECKS.items() if static.agent == agent.name)

def coordinator_prompt():
    roster = "\n".join(f"- {agent.name}: {agent.description} Its skills:\n"
                       + "\n".join(f"  - {skill.name} ({skill.category}): {skill.description}"
                                   for skill in agent.skills.values())
                       + tool_lines(agent)
                       for agent in AGENTS.values())
    return read_prompt(FLEET.folder / "coordinator.md", roster=roster, open_per_call=FLEET.open_pages_per_call)

def site_prompt(site, pages, page_ids):
    levels = site.accessibility
    checks = [f"accessibility (required: {levels.required}"
              + (f"; preferred: {levels.preferred}" if levels.preferred else "") + ")"
              if check == "accessibility" else check for check in site.checks]
    lines = [f"The site: {site.site.url}", " ".join(site.site.description.split())]
    if site.site.languages:
        lines.append(f"Its languages: {', '.join(site.site.languages)}")
    lines += ["", f"What to check: {', '.join(checks)}", f"At most {site.pages_per_area} pages to check per area.", "",
              "The personas, by id, with their priority:",
              *[f"- {persona.id} ({persona.priority}): {persona.who}" for persona in site.personas],
              f"The personas you add are {site.added_personas}.",
              "When a problem fails the run, the run " + ("stops there." if site.result.stop_at_first_fail
                                                         else "goes on and checks everything."), "",
              "The pages you can check, by id: URL, title, main heading, clicks from the start page, and the text of "
              "the first link the crawl followed to it:"]
    for page_id in page_ids:
        page = pages[page_id]
        details = [page["url"], f'"{page["title"]}"' if page["title"] else "no title"]
        if page.get("heading"):
            details.append(f'heading "{page["heading"]}"')
        details.append(f"depth {page['depth']}")
        if page.get("link_text"):
            details.append(f'linked as "{page["link_text"]}"')
        lines.append(f"- {page_id}: " + " · ".join(details))
    return "\n".join(lines)

def open_pages_tool(pages, page_ids):
    def open_pages(ids: list[str]):
        """Reads pages of the site, to see what they are about when their title and link text don't say. Returns
        each page's title, its first heading and the first words of its main text.

        Args:
            ids: The pages' ids, like p3.
        """
        if len(ids) > FLEET.open_pages_per_call:
            return {"error": f"open at most {FLEET.open_pages_per_call} pages per call"}
        opened = []
        for page_id in dict.fromkeys(ids):
            if page_id not in page_ids:
                opened.append({"id": page_id, "error": "not one of the pages listed to check"})
                continue
            read = fetch_page_text(pages[page_id]["url"])
            words = (read["text"] or "").split()[:FLEET.open_page_words]
            opened.append({key: value for key, value in {
                "id": page_id, "title": read["title"], "heading": read["heading"], "words": " ".join(words) or None,
                "error": read["error"]}.items() if value is not None})
        return opened
    return Tool(open_pages)

def page_paths(page_ids, pages):
    paths = []
    for page_id in page_ids:
        parts = urlsplit(pages[page_id]["url"])
        paths.append(parts.path + (f"?{parts.query}" if parts.query else ""))
    return ", ".join(paths)

def plan_summary(plan, pages):
    lines = ["Areas:"]
    for area in plan.areas:
        lines += [f"- {area.name}: {area.about}", f"    check: {page_paths(area.check, pages)}",
                  f"    all {len(area.pages)} pages: {page_paths(area.pages, pages)}"]
    lines.append("Hand-offs:")
    for number, hand_off in enumerate(plan.hand_offs, 1):
        lines += [f"{number}. {hand_off.agent} ({len(hand_off.pages)} pages): {hand_off.why}",
                  f"    pages: {page_paths(hand_off.pages, pages)}"]
        lines += [f"    skipped {page_paths([entry.page], pages)}: {entry.why}" for entry in hand_off.skipped]
    lines.append("Matrix:")
    for entry in plan.matrix:
        lines.append(f"- {entry.persona}")
        lines += [f"    {'CRITICAL ' if use.critical else ''}{use.area}: {use.why}" for use in entry.areas]
    if plan.added_personas:
        lines += ["Added personas:", *[f"- {entry.id}: {entry.who}\n    {entry.why}" for entry in plan.added_personas]]
    if plan.left_out:
        lines += ["Left out:", *[f"- {entry.area}: {entry.why}\n    {len(entry.pages)} pages: "
                                 f"{page_paths(entry.pages, pages)}" for entry in plan.left_out]]
    return "\n".join(lines)

async def plan_site(site, workspace, lead):
    pages, page_ids = workspace.pages, workspace.to_analyze()
    plan, usage = await run_agent_async(lead, coordinator_prompt(), site_prompt(site, pages, page_ids),
                                        [open_pages_tool(pages, page_ids)], SitePlan,
                                        lambda plan: plan_problems(plan, site, page_ids), reject,
                                        request_limit=FLEET.max_requests, output_name="submit_plan")
    if plan is None:
        return None, usage
    plan = settled(plan, site, page_ids)
    return (plan if plan.areas else None), usage
