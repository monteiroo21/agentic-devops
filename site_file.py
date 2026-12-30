import re
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit
import yaml
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError, model_validator
from common import IMPACTS, read_skill

WCAG_LEVEL = re.compile(r"WCAG (2\.[0-2]) (A|AA|AAA)")
LEVELS = ("A", "AA", "AAA")
AXE_TAGS = {("2.0", "A"): "wcag2a", ("2.0", "AA"): "wcag2aa", ("2.0", "AAA"): "wcag2aaa", ("2.1", "A"): "wcag21a",
            ("2.1", "AA"): "wcag21aa", ("2.2", "AA"): "wcag22aa"}
PERSONA_ID = re.compile(r"[a-z][a-z0-9-]*")
CHECKS = ("accessibility", "links")  # the skills' categories
PRIORITIES = ("primary", "secondary")

def axe_tags(level):
    version, grade = WCAG_LEVEL.fullmatch(level).groups()
    return [tag for (tag_version, tag_grade), tag in AXE_TAGS.items()
            if tag_version <= version and LEVELS.index(tag_grade) <= LEVELS.index(grade)]

class SiteFileError(Exception):
    pass

class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")

def web_url(url):
    if urlsplit(url).scheme not in ("http", "https") or not urlsplit(url).hostname:
        raise ValueError(f"must start with http:// or https://, got {url!r}")
    return url

def wcag_level(value):
    if not WCAG_LEVEL.fullmatch(value):
        raise ValueError(f"write it like 'WCAG 2.2 AA', not {value!r}")
    return value

def short_id(value):
    if not PERSONA_ID.fullmatch(value):
        raise ValueError(f"write it in lowercase letters, digits and hyphens, like blog-reader, not {value!r}")
    return value

WebUrl = Annotated[str, AfterValidator(web_url)]
WcagLevel = Annotated[str, AfterValidator(wcag_level)]
PersonaId = Annotated[str, AfterValidator(short_id)]

class SiteInfo(Strict):
    url: WebUrl
    description: str = Field(description="What the site is and what people find in it, in one to three sentences.")
    languages: list[str] = Field(description="The codes of the site's languages, like en. Empty if you can't tell.")

class Accessibility(Strict):
    required: WcagLevel = Field(description="The WCAG level the site must meet, like WCAG 2.2 AA.")
    preferred: WcagLevel | None = Field(description="A higher level, whose problems only warn, like WCAG 2.2 AAA. "
                                                    "null if there is none.")

    @model_validator(mode="after")
    def preferred_above(self):
        if self.preferred and not set(axe_tags(self.preferred)) - set(axe_tags(self.required)):
            raise ValueError(f"preferred ({self.preferred}) must ask for more than required ({self.required}), like "
                             "WCAG 2.2 AAA")
        return self

    def run_tags(self):
        # the axe rules to run: the required level's, which can fail the run, and the preferred level's, which only warn
        return list(dict.fromkeys(axe_tags(self.required) + (axe_tags(self.preferred) if self.preferred else [])))

class Persona(Strict):
    id: PersonaId = Field(description="A short id for them, in lowercase letters and hyphens, like blog-reader.")
    who: str = Field(description="Who they are and what they come to the site for, in one sentence.")
    priority: Literal[PRIORITIES] = Field(  # pyright: ignore[reportInvalidTypeForm]
        description="primary: the site is there for them, so what stops them matters most. secondary: they matter "
                    "less.")
    use_cases: list[str] = Field(description="What they come to the site to do, one sentence each.")

class FailRule(Strict):
    why: str = Field(description="Why these problems must fail the run, in one sentence.")
    check: Literal[(*CHECKS, "any")] = Field(  # pyright: ignore[reportInvalidTypeForm]
        description="accessibility: only problems that break WCAG. links: only links that don't work or don't lead "
                    "where they say, and images, stylesheets and scripts that are missing. any: both.")
    impact: Literal[(*IMPACTS, "any")] = Field(  # pyright: ignore[reportInvalidTypeForm]
        description="This impact or worse. critical stops a persona from doing what they came for, serious costs them "
                    "something they would want, moderate gets in their way, minor is hardly noticed.")
    found_by: Literal["tool", "model", "any"] = Field(
        description="tool: only what a tool found, which is a fact. model: only what an agent's model judged, which "
                    "can be wrong. any: both.")
    persona: Literal[(*PRIORITIES, "any")] = Field(  # pyright: ignore[reportInvalidTypeForm]
        description="Only problems in an area that is critical for a persona of this priority. any: anywhere on the "
                    "site.")

class Result(Strict):
    fail_when: list[FailRule] = Field(description="What fails the run: a problem that meets everything one of these "
                                                  "rules asks for. With no rules, no problem can.")
    stop_at_first_fail: bool = Field(description="true: the run stops at the first problem that fails it, and the "
                                                 "rest isn't checked. false: it checks everything.")

class SiteFile(Strict):
    site: SiteInfo
    checks: list[Literal[CHECKS]] = Field(  # pyright: ignore[reportInvalidTypeForm]
        min_length=1, description="What to check.")
    accessibility: Accessibility | None = None
    personas: list[Persona] = Field(min_length=1, description="The people who use the site.")
    added_personas: Literal[PRIORITIES] = Field(  # pyright: ignore[reportInvalidTypeForm]
        description="The priority of the personas a plan adds.")
    pages_per_area: int = Field(ge=1, description="The most pages to check in an area. Each page takes the agents "
                                                  "several minutes.")
    result: Result

    @model_validator(mode="after")
    def consistent(self):
        if "accessibility" in self.checks and self.accessibility is None:
            raise ValueError("checks has accessibility, so the file needs an accessibility section with its required "
                             "WCAG level")
        for field in ("id", "who"):
            values = [getattr(persona, field) for persona in self.personas]
            repeated = sorted({value for value in values if values.count(value) > 1})
            if repeated:
                raise ValueError(f"two personas have the same {field}: {', '.join(repeated)}")
        return self

class Header(Strict):
    # the brief's header
    url: WebUrl
    accessibility: WcagLevel
    primary: list[PersonaId] = []

def error_lines(error):
    return [f"{'.'.join(str(part) for part in problem['loc']) or 'the file'}: "
            f"{problem['msg'].removeprefix('Value error, ')}" for problem in error.errors()]

def bullets(lines):
    return "\n".join(f"- {line}" for line in lines)

def validated(data, model, what):
    try:
        return model.model_validate(data, extra="forbid")
    except ValidationError as error:
        raise SiteFileError(f"{what} has problems:\n{bullets(error_lines(error))}")

def read_yaml(path, model, what):
    try:
        data = yaml.safe_load(Path(path).read_text())
    except OSError as error:
        raise SiteFileError(f"can't read {what} {path}: {error.strerror or error}")
    except yaml.YAMLError as error:
        raise SiteFileError(f"{what} {path} isn't valid YAML: {error}")
    return validated(data, model, f"{what} {path}")

def load_site(path):
    return read_yaml(path, SiteFile, "the site file")

def load_brief(path):
    try:
        header, text = read_skill(Path(path))
    except OSError as error:
        raise SiteFileError(f"can't read the brief {path}: {error.strerror or error}")
    except (ValueError, yaml.YAMLError) as error:
        raise SiteFileError(f"the brief {path} needs a header between --- lines, with its url and its accessibility "
                            f"level: {error}")
    header = validated(header, Header, f"the header of the brief {path}")
    if not text:
        raise SiteFileError(f"the brief {path} has only a header: describe the site and its personas under it")
    return {"path": str(path), "header": header.model_dump(), "text": text}

def write_yaml(path, data, about):
    body = yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
    Path(path).write_text("".join(f"# {line}\n" for line in about) + "\n" + body)
