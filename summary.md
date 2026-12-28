# Current State

## Execution Flow Diagram

![Execution Flow Diagram](diagrams/flow-diagram-v2.png)

## Configuration File

Example:

```yaml
site:
  url: http://www.veloribeira.pt/
  description: >
    A bike shop in Porto. It sells bikes and gear, rents bikes, runs guided tours, and has a blog and help pages.
  languages: [en]

checks: [accessibility, links]

accessibility:
  required: WCAG 2.2 AA
  preferred: WCAG 2.2 AAA

personas:
  - id: tourist
    who: A tourist who wants to book a guided tour
    priority: primary
  - id: buyer
    who: A local who wants to buy a bike or gear
    priority: primary
  - id: renter
    who: A visitor who wants to rent a bike for a day
    priority: primary
  - id: support
    who: A customer who needs help with an order or a return
    priority: secondary
added_personas: secondary

pages_per_area: 3

result:
  fail_when:
    - {impact: critical, found_by: tool, persona: primary}
  stop_at_first_fail: false
```

In here, a brief description of the website is provided, as well as the checks to run (accessibility and links) and
the WCAG levels that should be verified: problems at the required level (WCAG 2.2 AA) can fail a run, while problems
found only at the preferred level (AAA) can only produce a warning. A set of base personas is also defined, explained
and given a priority (primary or secondary), and `added_personas` gives the priority of any persona the LLM adds.
Finally, I define a rule (`fail_when`) that sets which problems make a run end as FAIL, and `stop_at_first_fail`
chooses between stopping at the first such problem and checking everything. How the result is decided is explained
in the last section.

## Planning (blocks 2 and 3)

This configuration is passed onto the LLM (Gemini 3.5 Flash-Lite), together with the list of pages found by the
crawler. The crawler runs through the website first, following its links in a headless browser (up to 200 pages), so
that the agent has the perception of the contents of the website: for each page it receives the URL, the title, the
main heading, how many clicks it is from the start page and the text of the link that led to it, and it can open a
few pages to read the beginning of their text. With this, it divides the website into areas (parts of the site that
serve one purpose) and maps each persona onto the areas they use. It also marks
which of those areas are critical for that persona, i.e. areas that are essential for the experience of that user.
The prompt defines an area as critical "when the persona can't do what they came for if that area fails them, which
includes an area they can't get past to reach the rest" (`agents/coordinator.md`, step 5), and each mark comes with a
one-sentence reason. The result is a traceability matrix, persona → areas. The LLM may add a persona only when a part
of the site that people visit on its own is used by none of the base personas. Parts of the site that no persona uses
are left out of the run, with a reason.

The `pages_per_area` field sets how many pages are checked in each area. Instead of checking every page, the LLM
picks, for each area, the few pages that best represent it (for example, one or two product pages stand for all the
product pages), and chooses the sub-agents that check them. This keeps the run short, since every page checked costs
several sub-agent runs on a CPU.

Before the plan is accepted, the code checks it: every crawled page must be in exactly one area or left out, no area
may have more pages to check than `pages_per_area`, the chosen sub-agents must exist, and every persona must have a
row in the matrix. If any of these fails, the problems are sent back to the LLM, at most twice.

## Execution (blocks 4 and 5)

After the LLM plans out the run, defining which pages of each area should be checked, which sub-agents check them and
if any more personas need to be added, the code turns the plan into tasks: one task for each sub-agent on each page
to check (`decompose_plan`). LangGraph then runs these tasks and saves a checkpoint after each step, so a run that
stops can be resumed.

The sub-agents that own a deterministic QA tool are paired with it as a tool: the link agent with a link checker and
the page agent with axe-core. These run first, in a short run of the sub-agent whose only step is to call the tool,
on each page the plan picked. Their results are facts and go straight into the report, without being judged by a
model. With the configuration file provided as an example, the run can only FAIL through the errors found by these
deterministic tools. Since checking link status for broken links doesn't provide a severity for the error, in
contrast to axe-core, that decision is passed as a skill to the link agent, which rates the impact of each broken
link (critical, serious, moderate or minor) based on the personas, the areas the page belongs to and where the link
is on the page (for example, in the menu or in the page's content). If `stop_at_first_fail` is on, the run stops at
the first problem that matches the `fail_when` rule.

After the deterministic tools have finished running, each sub-agent's items on a page (links, images, headings) are
grouped into parts of at most 10, in order to provide smaller and more concise tasks to the sub-agents. An item that
appears in the same way on several pages, like a menu link, is only asked once. Each part is then given to its
sub-agent, a small model running locally on Ollama (qwen3:4b-instruct), one at a time, since the machine has no GPU.
There are four sub-agents, each with its own skills and tools:

- link agent: whether each link leads to what its text promises, and not to an error page, the homepage or a sign-in
  page instead;
- link-purpose agent: whether a user can tell where each link goes, from its text and the text around it;
- page agent: the page's title, its language and its headings;
- image agent: the images' alt text.

For each item, the sub-agent writes a short reason first and then its verdict: pass, fail or unsure. Every fail also
gets an impact and a suggested fix. The code checks that every item was answered and that every fail has an impact,
and sends back to the sub-agent what is missing.

## Result and Report (block 6)

After all sub-agents have finished running, the code aggregates the reports generated by each sub-agent into a final
report, in JSON and as an HTML page, which includes a view by persona: each persona's areas, the pages checked and the
problems found in them. It is also here where the final status of the run is decided, by code and without a model,
based on the problems found and on the `fail_when` rule. In this case, only problems rated as critical, that were
found by a deterministic tool and that are on a page of an area critical for a primary persona could fail a run.
Problems found only at the preferred WCAG level, and elements axe-core could not decide (left for manual review),
never fail it. The run ends as:

- FAIL, if at least one problem matches the rule;
- WARNING, if there are problems but none of them matches it;
- PASS, if no problems show up;
- ERROR, if the run could not build a plan.

This final piece still needs future work, where a sub-agent would receive each part of the reports generated and
would itself aggregate the results, avoiding making these aggregations solely on the code.
