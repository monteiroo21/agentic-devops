from pydantic import BaseModel, Field
from agent import run_agent_async
from catalogue import STATIC_CHECKS, UNITS, names_to_units
from common import CONFIG, read_prompt
from specialists import AGENTS

FLEET = CONFIG.fleet

class PlannedAgent(BaseModel):
    agent: str = Field(description="The agent's name, exactly as listed, like link-agent.")
    skills: list[str] = Field([], description="The skills to load, as listed for the agent. Leave it empty to load "
                                              "all of them.")

class NotPlanned(BaseModel):
    name: str = Field(description="The static check, agent or skill you won't run, exactly as listed.")
    reason: str = Field(description="Why you won't run it.")

class ExecutionPlan(BaseModel):
    static_checks: list[str] = Field(description="The static checks to run, by name.")
    agents: list[PlannedAgent] = Field(description="The agents to send, each with the skills to load.")
    left_out: list[NotPlanned] = Field(
        [], description="Every static check, agent or skill you won't run, with why. Empty if you run all of them.")

def planned_units(plan):
    units = [name for name in plan.static_checks if name in STATIC_CHECKS]
    for entry in plan.agents:
        if entry.agent in AGENTS:
            units += [skill for skill in entry.skills or AGENTS[entry.agent].skills if skill in UNITS]
    return set(units)

def left_out_units(plan):
    return {unit for entry in plan.left_out for unit in names_to_units(entry.name)}

def plan_problems(plan):
    problems = [f"{name!r} isn't a static check; they are {', '.join(STATIC_CHECKS)}"
                for name in plan.static_checks if name not in STATIC_CHECKS]
    for entry in plan.agents:
        agent = AGENTS.get(entry.agent)
        if agent is None:
            problems.append(f"{entry.agent!r} isn't an agent; they are {', '.join(AGENTS)}")
            continue
        unknown = [skill for skill in entry.skills if skill not in agent.skills]
        if unknown:
            problems.append(f"{agent.name} has no skill {', '.join(unknown)}; its skills are "
                            f"{', '.join(agent.skills)}")
    problems += [f"left_out names {entry.name!r}, which isn't a static check, agent or skill"
                 for entry in plan.left_out if not names_to_units(entry.name)]
    accounted = planned_units(plan) | left_out_units(plan)
    unaccounted = [unit for unit in UNITS if unit not in accounted]
    if unaccounted:
        problems.append(f"these are neither run nor in left_out: {', '.join(unaccounted)}")
    return problems

def reject(problems):
    return ("Plan not accepted:\n" + "\n".join(f"- {problem}" for problem in problems)
            + "\nFix them, then call submit_plan again.")

def settled(plan):
    skills = {}  # by agent: its skills, or None for all of them
    for entry in plan.agents:
        if entry.agent not in AGENTS:
            continue
        named = [skill for skill in entry.skills if skill in AGENTS[entry.agent].skills]
        if not entry.skills or skills.get(entry.agent, []) is None:
            skills[entry.agent] = None
        elif named:
            skills[entry.agent] = list(dict.fromkeys(skills.get(entry.agent, []) + named))
    agents = [PlannedAgent(agent=agent, skills=named or []) for agent, named in skills.items()]
    plan = plan.model_copy(update={"static_checks": list(dict.fromkeys(name for name in plan.static_checks
                                                                       if name in STATIC_CHECKS)),
                                   "agents": agents,
                                   "left_out": [entry for entry in plan.left_out if names_to_units(entry.name)]})
    accounted = planned_units(plan) | left_out_units(plan)
    plan.left_out += [NotPlanned(name=unit, reason="the coordinator's plan didn't mention it")
                      for unit in UNITS if unit not in accounted]
    return plan

def coordinator_prompt():
    static_checks = "\n".join(f"- {name} ({static.check}): {static.description}"
                              for name, static in STATIC_CHECKS.items())
    roster = "\n".join(f"- {agent.name}: {agent.description} Its skills:\n"
                       + "\n".join(f"  - {skill.name} ({skill.category}): {skill.description}"
                                   for skill in agent.skills.values())
                       for agent in AGENTS.values())
    return read_prompt(FLEET.folder / "coordinator.md", static_checks=static_checks, roster=roster)

async def plan_checks(request, lead):
    # the request is all the cloud model is sent: it plans from the catalogue, without seeing the site
    plan, usage = await run_agent_async(lead, coordinator_prompt(), request, [], ExecutionPlan, plan_problems, reject,
                                        request_limit=FLEET.max_requests, output_name="submit_plan")
    return (settled(plan) if plan is not None else None), usage
