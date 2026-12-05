from dataclasses import dataclass
from specialists import AGENT_OF, AGENTS

@dataclass(frozen=True)
class StaticCheck:
    description: str  # what it does, in its tool's description
    check: str  # links or accessibility: the analyzer that runs it
    source: str  # the source its findings name
    agent: str  # the agent that calls it, as its first step on each of its pages
    tool: str  # the name of the tool the agent calls it with

STATIC_CHECKS = {
    "link-checker": StaticCheck("requests every link, image, stylesheet and script on the page, and reports the ones "
                                "that are broken, unreachable or blocked.", "links", "checker", "link-agent",
                                "check_links"),
    "axe": StaticCheck("runs axe-core, an automated accessibility checker, on the page, and reports the rules the page "
                       "violates, and the elements axe-core couldn't decide, to check by hand.", "accessibility", "axe",
                       "page-agent", "run_axe"),
}
UNOWNED = [name for name, static in STATIC_CHECKS.items() if static.agent not in AGENTS]
if UNOWNED:
    raise ValueError(f"no agent in the config runs {', '.join(UNOWNED)}")

UNITS = {**{name: static.check for name, static in STATIC_CHECKS.items()},
         **{skill: AGENT_OF[skill].skills[skill].category for skill in AGENT_OF}}
NAME_CLASHES = (set(STATIC_CHECKS) & (set(AGENTS) | set(AGENT_OF))) | (set(AGENTS) & set(AGENT_OF))
if NAME_CLASHES:
    raise ValueError(f"static checks, agents and skills each need a name of their own: {', '.join(NAME_CLASHES)}")

def names_to_units(name):
    if name == "all":
        return list(UNITS)
    if name in AGENTS:
        return list(AGENTS[name].skills)
    return [name] if name in UNITS else []
