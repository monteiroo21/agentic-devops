import json
from pathlib import Path
from urllib.parse import urlsplit
from pydantic import BaseModel, Field
from pydantic_ai import Tool
from agent import run_agent_async
from catalogue import STATIC_CHECKS
from common import CONFIG, read_prompt
from crawl import checkable, pages_by_path, unopened
from site_file import Header, SiteFile, SiteFileError, bullets, read_yaml, write_yaml
from specialists import AGENTS
from tools.links import fetch_page_text

FLEET = CONFIG.fleet

class Step(BaseModel):
    step: str = Field(description="What the persona does there, in a few words, like: choose a book.")
    page: str = Field(description="The page they do it on, by its path, like /contact.")

class Journey(BaseModel):
    persona: str = Field(description="The persona's id, like buyer, as the site file or added_personas gives it.")
    use_case: str = Field(description="What they come to the site to do, in a few words, like: renew a loan.")
    critical: bool = Field(description="Whether it is what the persona came to the site for, so that they leave with "
                                       "nothing if they can't finish it.")
    why: str = Field(description="Why it is or isn't critical for this persona, in one sentence.")
    steps: list[Step] = Field(description="The pages they go through to do it, in order, from the page they start on "
                                          "to the one where it is done.")

class Area(BaseModel):
    name: str = Field(description="A short name for this part of the site, like Guided tours.")
    about: str = Field(description="What visitors come to this part of the site for, in one sentence.")
    pages: list[str] = Field(description="The paths of all its pages, like /contact: every page of the site that "
                                         "serves this purpose.")
    check: list[str] = Field(description="The pages to check, among its pages: the few that best show what its pages "
                                         "are like.")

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
    pages: list[str] = Field(description="The paths of all its pages.")
    why: str = Field(description="Why no persona uses it.")

class SkippedPage(BaseModel):
    page: str = Field(description="The page's path.")
    why: str = Field(description="Why this agent has nothing to check on it, in one sentence.")

class HandOff(BaseModel):
    agent: str = Field(description="The agent's name, like page-agent.")
    why: str = Field(description="Why it runs at this point in the order, in one sentence.")
    pages: list[str] = Field(description="The pages it checks, in the order it checks them (step 9): the ones picked "
                                         "to check in the areas, but the ones in skipped.")
    skipped: list[SkippedPage] = Field([], description="The pages to check that this agent has nothing to check on, "
                                                       "each with why. Almost always empty.")

class SitePlan(BaseModel):
    journeys: list[Journey] = Field(description="What each persona comes to the site to do, and the pages they go "
                                                "through to do it: at least one journey for each persona.")
    areas: list[Area] = Field(description="The parts of the site to check.")
    matrix: list[PersonaAreas] = Field(description="Every persona, the site file's and the ones you added, with the "
                                                   "areas they use.")
    added_personas: list[AddedPersona] = Field(
        [], description="The personas you added. Empty if the site file's personas use every area that matters.")
    left_out: list[LeftOutArea] = Field(
        [], description="The parts of the site no persona uses, one entry each, with why. Empty if there are "
                        "none.")
    hand_offs: list[HandOff] = Field(
        min_length=1, description="One hand-off for each agent whose skills are in the categories the site file asks "
                                  "to check, in the order the agents run (step 10): each checks all its pages before "
                                  "the next one starts.")

class PlanFile(SitePlan):
    crawl: str  # the crawl it was made from, a file in crawls/

class BriefAnswer(BaseModel):
    config: SiteFile = Field(description="The site file, written from the brief and the site's pages.")
    plan: SitePlan = Field(description="The plan that follows from that site file.")

def skills_for(agent_name, checks):
    # the agent's skills that check what the site file asks for
    return [name for name, skill in AGENTS[agent_name].skills.items() if skill.category in checks]

def unknown_names(plan, site, pages):
    # what the plan names that doesn't exist: pages, areas, personas and agents
    can_check = {page_id for page_id, page in pages.items() if checkable(page)}
    can_open = can_check | {page_id for page_id, page in pages.items() if unopened(page)}
    areas = {area.name for area in plan.areas}
    personas = {persona.id for persona in [*site.personas, *plan.added_personas]}
    agents = {name for name in AGENTS if skills_for(name, site.checks)}
    named = [*((f"area {area.name}", area.pages + area.check, can_check) for area in plan.areas),
             *((f"left_out {entry.area}", entry.pages, can_check) for entry in plan.left_out),
             *((f"{entry.agent}'s hand-off", entry.pages + [skipped.page for skipped in entry.skipped], can_check)
               for entry in plan.hand_offs),
             *((f"{entry.persona}'s journey {entry.use_case!r}", [step.page for step in entry.steps], can_open)
               for entry in plan.journeys)]
    problems = [f"{where}: {page} isn't one of the site's pages, or can't be checked"
                for where, names, known in named for page in dict.fromkeys(names) if page not in known]
    problems += [f"{entry.persona!r} is neither in the site file nor in added_personas"
                 for entry in [*plan.matrix, *plan.journeys] if entry.persona not in personas]
    problems += [f"{entry.persona}'s row in the matrix: {use.area!r} isn't one of the areas"
                 for entry in plan.matrix for use in entry.areas if use.area not in areas]
    problems += [f"hand_offs: {entry.agent!r} isn't an agent that checks {' or '.join(site.checks)}; they are "
                 f"{', '.join(sorted(agents))}" for entry in plan.hand_offs if entry.agent not in agents]
    return list(dict.fromkeys(problems))

def header_problems(config, header):
    primary = {persona.id for persona in config.personas if persona.priority == "primary"}
    problems = []
    if config.site.url != header.url:
        problems.append(f"site.url is {config.site.url}, and the brief's header says {header.url}")
    if "accessibility" not in config.checks or config.accessibility.required != header.accessibility:
        problems.append(f"the brief's header asks for {header.accessibility}: put accessibility in checks, with that "
                        "level as required")
    return problems + [f"the brief's header says {persona} is a primary persona: give them that id and priority"
                       for persona in header.primary if persona not in primary]

def reject(problems):
    return f"These problems need fixing:\n{bullets(problems)}\nFix them, then call submit_plan again."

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

def page_line(page_id, page):
    details = [f'"{page["title"]}"' if page["title"] else "no title"]
    if page.get("heading"):
        details.append(f'heading "{page["heading"]}"')
    details.append(f"depth {page['depth']}")
    if page.get("link_text"):
        details.append(f'linked as "{page["link_text"]}"')
    if unopened(page):
        details.append(page["error"] or f"status {page['status']}")
    return f"- {page_id}: " + " · ".join(details)

def persona_lines(site):
    lines = []
    for persona in site.personas:
        lines.append(f"- {persona.id} ({persona.priority}): {persona.who}")
        lines += [f"  - use case: {use_case}" for use_case in persona.use_cases]
    return lines

def page_lines(pages):
    lines = ["", "The pages you can check, by path: title, main heading, clicks from the start page, and the text of "
             "the first link the crawl followed to it:",
             *[page_line(page_id, page) for page_id, page in pages.items() if checkable(page)]]
    broken = [page_line(page_id, page) for page_id, page in pages.items() if unopened(page)]
    if broken:
        lines += ["", "The pages that don't open, with why. They can't be checked, so they go in no area and not in "
                  "left_out, but a journey that needs one keeps it as a step:", *broken]
    return lines

def site_prompt(site, pages):
    levels = site.accessibility
    checks = [f"accessibility (required: {levels.required}"
              + (f"; preferred: {levels.preferred}" if levels.preferred else "") + ")"
              if check == "accessibility" else check for check in site.checks]
    lines = [f"The site: {site.site.url}", " ".join(site.site.description.split())]
    if site.site.languages:
        lines.append(f"Its languages: {', '.join(site.site.languages)}")
    lines += ["", f"What to check: {', '.join(checks)}", f"At most {site.pages_per_area} pages to check per area.", "",
              "The personas, by id, with their priority:",
              *persona_lines(site),
              f"The personas you add are {site.added_personas}.",
              "When a problem fails the run, the run " + ("stops there." if site.result.stop_at_first_fail
                                                         else "goes on and checks everything.")]
    return "\n".join(lines + page_lines(pages))

def brief_prompt(header, text, pages):
    lines = ["The brief's header:", f"- url: {header.url}", f"- required level: {header.accessibility}"]
    if header.primary:
        lines.append(f"- primary personas, by id: {', '.join(header.primary)}")
    lines += ["", "The brief:", text]
    return "\n".join(lines + page_lines(pages))

def open_pages_tool(pages, page_ids):
    def open_pages(paths: list[str]):
        """Reads pages of the site, to see what they are about when their title and link text don't say. Returns
        each page's title, its first heading and the first words of its main text.

        Args:
            paths: The pages' paths, as the list gives them.
        """
        if len(paths) > FLEET.open_pages_per_call:
            return {"error": f"open at most {FLEET.open_pages_per_call} pages per call"}
        opened = []
        for page_id in dict.fromkeys(paths):
            if page_id not in page_ids:
                opened.append({"page": page_id, "error": "not one of the pages listed to check"})
                continue
            read = fetch_page_text(pages[page_id]["url"])
            words = (read["text"] or "").split()[:FLEET.open_page_words]
            opened.append({key: value for key, value in {
                "page": page_id, "title": read["title"], "heading": read["heading"], "words": " ".join(words) or None,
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
    lines = ["Journeys:"]
    for journey in plan.journeys:
        lines.append(f"- {journey.persona}: {'CRITICAL ' if journey.critical else ''}{journey.use_case}: {journey.why}")
        lines += [f"    {number}. {step.step}: {page_paths([step.page], pages)}"
                  + (" (doesn't open)" if unopened(pages[step.page]) else "")
                  for number, step in enumerate(journey.steps, 1)]
    lines.append("Areas:")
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

async def ask_for_plan(submission, instructions, prompt, review, workspace, lead):
    # the orchestrator's answer, and the problems still in it once it was sent back twice
    answer, usage = await run_agent_async(lead, instructions, prompt,
                                          [open_pages_tool(workspace.pages, workspace.to_analyze())], submission,
                                          review, reject, request_limit=FLEET.max_requests, output_name="submit_plan")
    return answer, review(answer) if answer else [], usage

async def plan_from_brief(brief, workspace, lead):
    header, pages = Header.model_validate(brief["header"]), workspace.pages

    def review(answer):
        return header_problems(answer.config, header) + unknown_names(answer.plan, answer.config, pages)

    return await ask_for_plan(BriefAnswer, coordinator_prompt(), brief_prompt(header, brief["text"], pages),
                              review, workspace, lead)

async def plan_from_site(site, workspace, lead):
    return await ask_for_plan(SitePlan, coordinator_prompt(), site_prompt(site, workspace.pages),
                              lambda plan: unknown_names(plan, site, workspace.pages), workspace, lead)

def config_path(brief_path):
    return str(Path(brief_path).with_suffix(".config.yaml"))

def plan_path(site_path):
    return site_path.removesuffix(".yaml").removesuffix(".config") + ".plan.yaml"

def run_command(site_path, path=None):
    return f"uv run fleet.py --site {site_path}" + (f" --plan-from {path}" if path else "")

def save_config(path, config, brief_path):
    write_yaml(path, config.model_dump(), [
        f"The site's configuration, as the orchestrator wrote it from {brief_path}. Edit it where you don't agree.",
        f"To run it with the same plan:  {run_command(path, plan_path(path))}",
        f"To make a new plan with it:  {run_command(path)} --overwrite"])

def save_plan(path, plan, crawl_file, site_path):
    write_yaml(path, {"crawl": crawl_file, **plan.model_dump()}, [
        f"The plan for {site_path}, as the orchestrator wrote it. Edit it where you don't agree.",
        "Each agent checks the pages in its hand-off, in that order.",
        f"To run it:  {run_command(site_path, path)}"])

def load_plan(path):
    # the plan with the pages of the crawl it was made from, as a run keeps them
    plan = read_yaml(path, PlanFile, "the plan file")
    try:
        crawl = json.loads((CONFIG.crawl.folder / plan.crawl).read_text())
    except OSError:
        raise SiteFileError(f"the crawl that {path} was made from, {plan.crawl}, isn't there any more: make a new plan "
                            "with --overwrite instead of --plan-from")
    return {"plan": plan.model_dump(exclude={"crawl"}), "pages": pages_by_path(crawl),
            "crawl": {"started_at": crawl["started_at"], "file": plan.crawl, "reused": True, "seconds": 0.0}}
