import json
from urllib.parse import unquote, urldefrag, urlsplit
from pydantic_ai import Tool
from analyzers.links import leads_to_page
from common import CONFIG, docstring_with, with_ids, without
from tools.links import check_url, fetch_page_text
from tools.page_content import item_for_model

FLEET = CONFIG.fleet
WEB = ("http", "https")
NOT_WORKING = ("broken", "unreachable")

def element_id(item_id, skill):
    return f"{skill}:{item_id}"

def first_words(text, count):
    words = (text or "").split()
    return " ".join(words[:count]) + (" …" if len(words) > count else "") if words else None

def filled(entry):
    return {key: value for key, value in entry.items() if value is not None}

def merged(*parts):
    # the answers of several dicts in one, those given under the same key in both put together
    answers = {}
    for part in parts:
        for key, value in part.items():
            if isinstance(value, dict) and isinstance(answers.get(key), dict):
                answers[key] = {**answers[key], **value}
            else:
                answers[key] = value
    return answers

def by_why(answers):
    grouped = {}
    for (item_id, _), why in answers:
        grouped.setdefault(why, []).append(item_id)
    return [{"why": why, "items": items} for why, items in grouped.items()] or None

def url_key(url):
    parts = urlsplit(url)
    return parts.scheme, (parts.hostname or "").lower(), parts.port, unquote(parts.path).rstrip("/"), parts.query

def same_page(url, other):
    first, second = urlsplit(url), urlsplit(other)
    return ((first.hostname, first.path.rstrip("/"), first.query)
            == (second.hostname, second.path.rstrip("/"), second.query))

class Toolkit:
    tools_given = ()  # the tools it gives, as the agent's file names them
    listing = ()  # the tools that list the items, which the agent must call before it hands in its findings
    checks = ("accessibility",)  # the analyzers it needs the page collected by
    batched = True  # whether its items are split into runs of at most FLEET.batch_size
    example_ids = ()  # two ids like the ones its items have, for the example of answers

    def __init__(self, work, skills):
        self.work = work
        self.skills = {skill.name: skill for skill in skills}  # the skills the task loads
        self.order = []  # every item id, in page order
        self.skill_of = {}  # by item id: the one skill it is asked for
        self.needs = {}  # by item id: the skills it still needs an answer for, its own or none
        self.total = 0  # the (item, skill) pairs on the page, the ones answered on earlier pages included
        self.asked = []  # every (item id, skill, what the agent is shown, what the report keeps, judged on its own)
        self.run = None
        self.batch = []  # the ids of the items the current run checks
        self.keep = None

    @property
    def content(self):
        return self.work.analyzers["accessibility"].content

    @property
    def axe(self):
        return self.work.analyzers["accessibility"].axe

    def unavailable(self):
        if self.work.lands_on:
            return "lands on another page", None, self.work.lands_on
        if self.content is None:
            return "failed", "the tools couldn't read the page", None
        return None

    def ask(self, skill, entries, page_only=False):
        if skill not in self.skills:
            return
        found = self.skills[skill]
        about = {"category": found.category, "wcag": found.wcag_tags, "help_url": found.help_url}
        elements = [(element_id(item_id, skill), shown, {**about, **kept}) for item_id, shown, kept in entries]
        self.asked += [(item_id, skill, shown, {**about, **kept}, not page_only) for item_id, shown, kept in entries]
        for item_id, _, _ in entries:
            if self.skill_of.setdefault(item_id, skill) != skill:
                raise ValueError(f"{item_id} is asked for {self.skill_of[item_id]} and {skill}: an item has one skill")
            if item_id not in self.order:
                self.order.append(item_id)
        self.total += len(elements)
        for task in self.work.questions.prepare(skill, "", elements, batched=not page_only):
            for item in task.items:
                self.needs.setdefault(item["id"].split(":", 1)[1], []).append(skill)

    def prepare(self):
        # the items still to judge, in page order
        self.items()
        return [item_id for item_id in self.order if item_id in self.needs]

    def items(self):
        raise NotImplementedError  # calls ask() for each skill

    def left_out(self):
        return len([item_id for item_id in self.order if item_id not in self.needs])

    def start(self, run, batch, keep):
        self.run, self.batch, self.keep = run, batch, keep
        self.last_given = None  # the answers of the part's last record_findings call or reply, as given
        self.stuck = None  # why the part can't go on, once it can't

    def uncalled(self):
        # the tools that list the items, which the run hasn't called yet
        return [tool for tool in self.listing if not self.run.tool_calls[tool]]

    def task_text(self):
        return ""  # what the task tells the agent besides the page, like the items it carries

    def page_error(self, url, tool):
        if not same_page(url, self.run.url):
            return {"error": f"you were asked to check {self.run.url}: call {tool} with that URL"}
        self.run.tool_calls[tool] += 1
        return None

    def looked_up(self, ids, tool, show):
        self.run.tool_calls[tool] += 1
        results = []
        for item_id in dict.fromkeys(ids):
            if item_id in self.batch:
                results.append({"id": item_id, **show(item_id)})
            else:
                results.append({"id": item_id, "error": "no item with this id was listed"})
        return results

    def refused(self, entry):
        return None  # why a finding on an item it was given isn't accepted, if it isn't

    def tools(self):
        raise NotImplementedError  # the tools its agent's file lists

    def offered_tools(self):
        named = {tool for skill in self.skills.values() for tool in skill.tools} | set(self.listing)
        return [tool for tool in self.tools() if tool.name in named]

    def answers_example(self, finding):
        answers = dict(zip(self.example_ids, (finding.PASS_EXAMPLE, finding.FAIL_EXAMPLE)))
        return json.dumps({"answers": answers}, ensure_ascii=False)

    def record(self, finding, answers):
        uncalled = self.uncalled()
        if uncalled:
            return {"error": f"call {' and '.join(uncalled)} with {self.run.url} first: it lists the items to check"}
        if not isinstance(answers, dict):
            return {"error": f"give the answers by item id, like {self.answers_example(finding)}"}
        given = [finding.from_given(item_id, skill, answer) for item_id, skill, answer in self.triples(answers)]
        kept, refused, not_asked, changed = self.keep(given)
        if kept == 0 and answers == self.last_given:
            self.stuck = "it sent the same answers again, unchanged, and none of them could be recorded"
        self.last_given = answers
        return filled({"recorded": kept,
                       "changed": [{"id": item_id, "from": before, "to": after}
                                   for (item_id, _), before, after in changed] or None,
                       "refused": by_why(refused), "not_asked": by_why(not_asked),
                       "unanswered": [item_id for item_id, _ in self.run.unanswered()],
                       "needs_impact": [item_id for item_id, _ in self.run.needs_impact] or None})

    def triples(self, answers):
        found = []
        for key, entry in answers.items():
            if key in self.skills and key not in self.skill_of and isinstance(entry, dict):
                self.run.skill_first += len(entry)
                found += list(entry.items())
            else:
                found.append((key, entry))
        return [(item_id, self.skill_for(item_id), self.unnested(answer)) for item_id, answer in found]

    def skill_for(self, item_id):
        if item_id in self.skill_of:
            return self.skill_of[item_id]
        return next(iter(self.skills)) if len(self.skills) == 1 else ""  # an id the tools never listed

    def unnested(self, answer):
        if not isinstance(answer, dict):
            return answer
        inner = [key for key in answer if key in self.skills]
        if not inner:
            return answer
        self.run.nested += 1
        fields = {key: value for key, value in answer.items() if key not in inner}
        value = answer[inner[0]]
        return {**fields, **value} if isinstance(value, dict) else {**fields, "verdict": value}

    def record_reply(self, finding, text):
        start = text.find("{")
        if start < 0:
            return None
        try:
            given, _ = json.JSONDecoder().raw_decode(text[start:])  # what follows it, like a brace too many, is left
        except ValueError:
            return None
        if isinstance(given, dict) and isinstance(given.get("answers"), dict):
            given = merged(given.pop("answers"), given)
        if not (isinstance(given, dict) and given and all(isinstance(value, dict) for value in given.values())):
            return None
        return self.record(finding, given)

    def record_tool(self, finding):
        answer_type = finding.REASONED

        @docstring_with(example=self.answers_example(finding), fail=finding.fail_example())
        def record_findings(answers: dict[str, answer_type]):  # pyright: ignore[reportInvalidTypeForm]
            """Records your answers, in answers by item id, like {example}: each answer an object that starts with
            its reason, and then gives its verdict: pass, fail or unsure, a fail also with its impact and
            suggested_fix, like {fail}. One answer for each item. The answers it records are kept, so don't send them
            again. Returns how many answers it recorded; the earlier answers that a later fail replaced (changed); the
            ones it refused, by why, to give again fixed; the ones it didn't take because this part doesn't ask them
            (not_asked), by why, so check their ids against what the tools listed; the items still without an answer
            (unanswered); and the fails it recorded without their impact (needs_impact), to give again with it. When
            nothing is unanswered, call submit_findings.

            Args:
                answers: By the item's id, its answer.
            """

        def record_as_given(answers=None, **items):
            if isinstance(answers, str):
                try:
                    answers = json.loads(answers)  # the answers written as a string of JSON
                except ValueError:
                    pass
            if answers is None:
                answers = items  # the items given without the answers argument around them
            elif isinstance(answers, dict) and items:
                answers = merged(answers, items)  # some items given beside the answers argument
            if not self.uncalled():
                self.run.tool_calls["record_findings"] += 1
            return self.record(finding, answers)

        shown = Tool(record_findings).tool_def
        return Tool.from_schema(record_as_given, name=shown.name, description=shown.description,
                                json_schema=shown.parameters_json_schema)

def page_links(work):
    # by id: every link on the page, as the browser shows it and as the link checker requested it
    page_url = work.url
    checker = work.analyzers["links"].links if work.collected["links"] else []
    checks = {url_key(link["url"]): link["check"] for link in checker}
    content = work.analyzers["accessibility"].content
    shown = [] if content is None or work.lands_on else content["links"]
    links, seen = [], set()
    for link in shown:
        url = urldefrag(link["href"])[0]
        check = None
        if urlsplit(url).scheme in WEB and not same_page(url, page_url):
            check = checks.get(url_key(url)) or check_url(url)
        links.append({"url": url, "text": link["text"], "shown": link, "check": check})
        seen.add(url_key(url))
    links += [{"url": link["url"], "text": link["text"] or "", "shown": None, "check": link["check"]}
              for link in checker if link["tag"] == "a" and url_key(link["url"]) not in seen]
    return dict(with_ids(links, "link"))

class LinkTools(Toolkit):
    tools_given = ("list_links", "get_destination_summary")
    listing = ("list_links",)
    checks = ("links", "accessibility")
    example_ids = ("link-3", "link-7")

    def __init__(self, work, skills):
        super().__init__(work, skills)
        self.links = {}  # by id: {"url", "text", "shown": what the browser shows of it, or None, "check"}
        self.read = set()  # the ids whose destination the agent read

    def unavailable(self):
        if not self.work.collected["links"] and (self.content is None or self.work.lands_on):
            return "failed", "the tools couldn't read the page", None
        return None

    def items(self):
        # every link that leads to a web page that answers, redirected or not: broken ones are the link checker's
        self.links = page_links(self.work)
        self.ask("destination", [(item_id, {"url": link["url"], "text": link["text"]},
                                  {"url": link["url"], "rule": "destination"})
                                 for item_id, link in self.links.items()
                                 if link["check"] is not None and leads_to_page({"tag": "a", "check": link["check"]})])

    def row(self, item_id):
        link, check = self.links[item_id], self.links[item_id]["check"]
        row = {"id": item_id, "text": link["text"], "url": link["url"]}
        if check["redirects"]:
            row["redirects"] = len(check["redirects"])
        if check["final_url"] and check["final_url"] != link["url"]:
            row["final_url"] = check["final_url"]
        return row

    def destinations(self, ids):
        # each page these links lead to once, by the URL they ended on, with the ids and texts of the links to it
        pages, errors = {}, []
        for item_id in dict.fromkeys(ids):
            if item_id not in self.batch:
                errors.append({"id": item_id, "error": "no item with this id was listed"})
                continue
            link = self.links[item_id]
            check = link["check"]
            if item_id not in self.read:
                self.read.add(item_id)
                self.run.read.append(item_id)
            if check["final_url"] not in pages:
                read = fetch_page_text(check["final_url"])  # in Chromium, as the link checker's summary isn't
                words = (read["text"] or "").split()[:CONFIG.links.summary_words]
                pages[check["final_url"]] = {
                    "url": check["final_url"],
                    **filled({"status": check["status"], "title": read["title"], "heading": read["heading"],
                              "words": " ".join(words) or None, "word_count": read["word_count"],
                              "error": read["error"]}),
                    "links": []}
            pages[check["final_url"]]["links"].append({"id": item_id, "text": link["text"]})
        return filled({"pages": list(pages.values()) or None, "errors": errors or None})

    def refused(self, entry):
        if entry.verdict != "unsure" and entry.item_id not in self.read:
            return ("you haven't read the page it leads to: read it with get_destination_summary, or answer "
                    "unsure")
        return None

    def tools(self):
        def list_links(url: str):
            """Lists the links on the page to check, each with an id, its text, its URL and, if it was redirected,
            how many redirects it took and the URL it ended on (final_url). Only links to a web page that answers
            are listed, and links already judged on other pages of the site are left out.

            Args:
                url: The URL of the page you were asked to check.
            """
            error = self.page_error(url, "list_links")
            if error:
                return error
            return filled({"page": self.run.url, "links": [self.row(item_id) for item_id in self.batch],
                           "already_judged_elsewhere": self.left_out() or None, "part": self.run.batch})

        def get_destination_summary(ids: list[str]):
            """Reads the pages that the links with these ids lead to, as list_links listed them. Returns each page
            once, however many of the links lead to it: the URL the links ended on, its status, title, first heading,
            first words (words) and how many words its main text has (word_count), and the ids and texts of the links
            that lead to it.

            Args:
                ids: The ids of the links, like link-3.
            """
            self.run.tool_calls["get_destination_summary"] += 1
            return self.destinations(ids)

        return [Tool(list_links), Tool(get_destination_summary)]

class LinkPurposeTools(Toolkit):
    tools_given = ("list_links", "get_link_context")
    listing = ("list_links",)
    checks = ("links", "accessibility")  # the link checker's results leave out the broken links
    example_ids = ("link-3", "link-7")

    def __init__(self, work, skills):
        super().__init__(work, skills)
        self.links = {}

    def items(self):
        self.links = page_links(self.work)
        self.ask("link-purpose", [
            (item_id, {**item_for_model(without(link["shown"], "selector", "href", "layout"), "text"),
                       "url": link["url"]},
             {"selector": link["shown"]["selector"], "url": link["url"]})
            for item_id, link in self.links.items()
            if link["shown"] is not None
            and not (link["check"] is not None and link["check"]["verdict"] in NOT_WORKING)
            and any(link["shown"].get(key) for key in ("text", "aria_label", "image_alt", "title"))])

    def row(self, item_id):
        link = self.links[item_id]
        row = {"id": item_id, "text": link["text"],
               **{key: link["shown"][key] for key in ("aria_label", "image_alt") if link["shown"].get(key)}}
        same = [other for other in self.skill_of if other != item_id and link["text"].strip()
                and self.links[other]["text"].strip().casefold() == link["text"].strip().casefold()
                and url_key(self.links[other]["url"]) != url_key(link["url"])]
        if same:
            row["same_text_as"] = same
        return row

    def context(self, item_id):
        shown = self.links[item_id]["shown"]
        context = item_for_model({key: shown.get(key) for key in ("text", "aria_label", "image_alt", "title",
                                                                  "context", "heading")}, "text")
        if len(context) == 1:
            context["note"] = "it has no title, no text around it and no heading"
        return context

    def tools(self):
        def list_links(url: str):
            """Lists the links on the page to check, each with an id, its text, its aria_label if it has one, the
            alt of its image if the link has no text but an image (image_alt), and the ids of the other links on the
            page with the same text that lead somewhere else (same_text_as). Links already judged on other pages of
            the site are left out.

            Args:
                url: The URL of the page you were asked to check.
            """
            error = self.page_error(url, "list_links")
            if error:
                return error
            return filled({"page": self.run.url, "links": [self.row(item_id) for item_id in self.batch],
                           "already_judged_elsewhere": self.left_out() or None, "part": self.run.batch})

        def get_link_context(ids: list[str]):
            """Returns the context of the links with these ids, as list_links listed them, same_text_as included:
            each one's text, aria_label and image_alt again, its title attribute, the text around it (context: the
            sentence, paragraph, list item or table cell it is in) and the heading of its section. Fields a link
            doesn't have are left out.

            Args:
                ids: The ids of the links, like link-3.
            """
            self.run.tool_calls["get_link_context"] += 1
            return {"links": [{"id": item_id, **self.context(item_id)} if item_id in self.skill_of
                              else {"id": item_id, "error": "no link with this id was listed"}
                              for item_id in dict.fromkeys(ids)]}

        return [Tool(list_links), Tool(get_link_context)]

class PageTools(Toolkit):
    tools_given = ("get_page_meta", "get_headings", "get_text_sample")
    batched = False
    EXAMPLE_IDS = {"heading": ("h-3", "h-4"), "page-title": ("title",), "page-language": ("lang",)}

    @property
    def listing(self):
        return ((("get_page_meta",) if {"page-title", "page-language"} & set(self.skills) else ())
                + (("get_headings",) if "heading" in self.skills else ()))

    @property
    def example_ids(self):
        skills = list(self.skills)
        if len(skills) > 1:
            return [self.EXAMPLE_IDS[skill][0] for skill in skills[:2]]
        return list(self.EXAMPLE_IDS[skills[0]])

    def items(self):
        content = self.content
        self.ask("page-title", [("title", {"title": content["title"]}, {"selector": None})], page_only=True)
        self.ask("page-language",
                 [("lang", filled({"lang": content["lang"]}), {"selector": None})]
                 + [(item_id, without(part, "selector"), {"selector": part["selector"]})
                    for item_id, part in with_ids(content["parts"], "part")], page_only=True)
        # the headings every page shares, like the footer's, are judged once for the site, with their outline
        headings = list(with_ids(content["headings"], "h"))
        outline = [f"h{heading['level']} {heading['text']}" for _, heading in headings if heading.get("layout")]
        self.ask("heading", [(item_id, item_for_model(without(heading, "selector"), "text"),
                              {"selector": heading["selector"]})
                             for item_id, heading in headings if not heading.get("layout")], page_only=True)
        self.ask("heading", [(item_id, {**item_for_model(without(heading, "selector", "layout"), "text"),
                                        "outline": outline}, {"selector": heading["selector"]})
                             for item_id, heading in headings if heading.get("layout")])
        self.headings = headings

    def tools(self):
        content, words = self.content, FLEET.page_text_words

        def get_page_meta(url: str):
            """Returns the page's items for the page-title and page-language skills, each with an id and its skill:
            its title (id title), its lang attribute (id lang: with no lang field, the page has no lang attribute),
            and the parts of the page that have a lang of their own, each with its lang and the start of its text
            (ids like part-1).

            Args:
                url: The URL of the page you were asked to check.
            """
            error = self.page_error(url, "get_page_meta")
            if error:
                return error
            items = []
            if "page-title" in self.skills:
                items.append({"id": "title", "skill": "page-title", "title": content["title"]})
            if "page-language" in self.skills:
                items.append(filled({"id": "lang", "skill": "page-language", "lang": content["lang"]}))
                items += [{"id": item_id, "skill": "page-language", "lang": part["lang"],
                           "text": first_words(part["text"], FLEET.part_words)}
                          for item_id, part in with_ids(content["parts"], "part")]
            return {"page": self.run.url, "items": items}

        def get_headings(url: str):
            """Returns the page's headings in page order, each with an id, its level, its text and the first words
            of the text under it (section_text). A heading marked shared is in the part every page of the site
            shares, like its header or footer; shared headings already judged on other pages are left out.

            Args:
                url: The URL of the page you were asked to check.
            """
            error = self.page_error(url, "get_headings")
            if error:
                return error
            judged = "heading" in self.skills
            rows = []
            for item_id, heading in self.headings:
                shared = bool(heading.get("layout"))
                if shared and (not judged or item_id not in self.needs):
                    continue
                rows.append(filled({"id": item_id if judged else None, "level": heading["level"],
                                    "text": heading["text"],
                                    "section_text": first_words(heading.get("section_text"), FLEET.section_words),
                                    "shared": True if shared else None}))
            return {"page": self.run.url, "headings": rows}

        @docstring_with(words=words)
        def get_text_sample(url: str, from_word: int = 0):
            """Returns {words} words of the page's main text, starting at word from_word, with how many words the
            text has in all (word_count) and, if there is more, the word to start the next call at (next_word).

            Args:
                url: The URL of the page you were asked to check.
                from_word: The word to start at: 0 for the start of the text, or next_word from an earlier call.
            """
            error = self.page_error(url, "get_text_sample")
            if error:
                return error
            text = content["text"].split()
            start = max(from_word, 0)
            return filled({"from_word": start, "text": " ".join(text[start:start + words]),
                           "word_count": len(text), "next_word": start + words if start + words < len(text) else None})

        return [Tool(get_page_meta), Tool(get_headings), Tool(get_text_sample)]

class ImageTools(Toolkit):
    tools_given = ("list_images", "get_image_context")
    listing = ("list_images",)
    example_ids = ("img-3", "img-7")

    def items(self):
        self.images = dict(with_ids(self.content["images"], "img"))
        self.ask("alt-text", [(item_id, item_for_model(without(image, "selector"), "link_text"),
                               {"selector": image["selector"]})
                              for item_id, image in self.images.items()
                              if image["alt"] is not None and image["link_text"] != ""])

    def row(self, item_id):
        image = self.images[item_id]
        src = image["src"] or ""
        filename = "a data: URI" if src.startswith("data:") else urlsplit(src).path.rsplit("/", 1)[-1] or src or None
        return filled({"id": item_id, "filename": filename, "alt": image["alt"],
                       "in_link": image["link_text"] is not None})

    def context(self, item_id):
        # the image's file name and alt again, as list_images showed them, so its verdict can be judged from this row
        image = self.images[item_id]
        context = filled({key: image.get(key) for key in ("caption", "context", "heading", "link_text", "link_url")})
        if "context" in context and context["context"] in (image.get("link_text"), image.get("caption")):
            context.pop("context")  # the same text twice
        if not context:
            context["note"] = "it has no caption, no text around it and no heading, and isn't in a link"
        listed = self.row(item_id)
        listed.pop("id")
        listed.pop("in_link")
        return {**listed, **context}

    def tools(self):
        def list_images(url: str):
            """Lists the images on the page to check, each with an id, its file name, its alt text and whether it
            is in a link (in_link). An empty alt is alt="". Images with no alt attribute, and images that are all
            there is in a link, are left out, since other checks judge them, and so are images already judged on
            other pages of the site.

            Args:
                url: The URL of the page you were asked to check.
            """
            error = self.page_error(url, "list_images")
            if error:
                return error
            return filled({"page": self.run.url, "images": [self.row(item_id) for item_id in self.batch],
                           "already_judged_elsewhere": self.left_out() or None, "part": self.run.batch})

        def get_image_context(ids: list[str]):
            """Returns the context of the images with these ids, as list_images listed them: each one's file name and
            alt again, its caption, the text around it (context), the heading of its section and, for an image in a
            link, the link's text (link_text) and the URL it leads to (link_url). Fields an image doesn't have are left
            out.

            Args:
                ids: The ids of the images, like img-3.
            """
            return {"images": self.looked_up(ids, "get_image_context", self.context)}

        return [Tool(list_images), Tool(get_image_context)]

TOOLKITS = {"link-agent": LinkTools, "link-purpose-agent": LinkPurposeTools, "page-agent": PageTools,
            "image-agent": ImageTools}
