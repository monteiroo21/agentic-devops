import re
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from common import IMPACTS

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

class SiteInfo(Strict):
    url: str
    description: str
    languages: list[str] = []

    @field_validator("url")
    @classmethod
    def web_url(cls, url):
        if urlsplit(url).scheme not in ("http", "https") or not urlsplit(url).hostname:
            raise ValueError(f"must start with http:// or https://, got {url!r}")
        return url

class Accessibility(Strict):
    required: str  # like WCAG 2.2 AA: problems at this level can fail the run
    preferred: str | None = None  # problems at this level only warn

    @field_validator("required", "preferred")
    @classmethod
    def wcag_level(cls, value):
        if value is not None and not WCAG_LEVEL.fullmatch(value):
            raise ValueError(f"write it like 'WCAG 2.2 AA', not {value!r}")
        return value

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
    id: str  # like buyer: how the plan, the ratings and the report name them
    who: str  # who they are and what they come to the site for
    # how much the team cares about them, which fail_when rules can name
    priority: Literal[PRIORITIES]  # pyright: ignore[reportInvalidTypeForm]

    @field_validator("id")
    @classmethod
    def short_id(cls, value):
        if not PERSONA_ID.fullmatch(value):
            raise ValueError(f"write it in lowercase letters, digits and hyphens, like blog-reader, not {value!r}")
        return value

class FailRule(Strict):
    # a problem fails the run when it matches every field the rule gives
    # this impact or worse
    impact: Literal[IMPACTS] | None = None  # pyright: ignore[reportInvalidTypeForm]
    found_by: Literal["tool", "model"] | None = None
    # on a page of an area critical for a persona of this priority
    persona: Literal[PRIORITIES] | None = None  # pyright: ignore[reportInvalidTypeForm]

class Result(Strict):
    fail_when: list[FailRule] = []
    stop_at_first_fail: bool = False

class SiteFile(Strict):
    site: SiteInfo
    checks: list[Literal[CHECKS]] = Field(min_length=1)  # pyright: ignore[reportInvalidTypeForm]
    accessibility: Accessibility | None = None
    personas: list[Persona] = Field(min_length=1)
    # the priority of the personas the orchestrator adds
    added_personas: Literal[PRIORITIES] = "secondary"  # pyright: ignore[reportInvalidTypeForm]
    pages_per_area: int = Field(3, ge=1)
    result: Result = Result()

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

def load_site(path):
    try:
        data = yaml.safe_load(Path(path).read_text())
    except OSError as error:
        raise SiteFileError(f"can't read the site file {path}: {error.strerror or error}")
    except yaml.YAMLError as error:
        raise SiteFileError(f"the site file {path} isn't valid YAML: {error}")
    try:
        return SiteFile.model_validate(data)
    except ValidationError as error:
        problems = "\n".join(f"- {'.'.join(str(part) for part in problem['loc']) or 'the file'}: {problem['msg']}"
                             for problem in error.errors())
        raise SiteFileError(f"the site file {path} has problems:\n{problems}")
