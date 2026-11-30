from dataclasses import dataclass
from specialists import AGENT_OF, AGENTS

@dataclass(frozen=True)
class StaticCheck:
    description: str  # what it does, in the coordinator's list of static checks
    check: str  # links or accessibility: the analyzer that runs it
    source: str  # the source its findings name

STATIC_CHECKS = {
    "link-checker": StaticCheck("requests every link, image, stylesheet and script on the page, and reports the ones "
                                "that are broken, unreachable or blocked.", "links", "checker"),
    "axe": StaticCheck("runs axe-core, an automated accessibility checker, on the page, and reports the rules the page "
                       "violates, and the elements axe-core couldn't decide, which the axe-review agent judges.",
                       "accessibility", "axe"),
}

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
