import re
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from common import IMPACTS

WCAG_LEVEL = re.compile(r"WCAG 2\.[0-2] (A|AA|AAA)")
CHECKS = ("accessibility", "links")  # the skills' categories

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

class FailRule(Strict):
    # a problem fails the run when it matches every field the rule gives
    impact: Literal[IMPACTS] | None = None  # pyright: ignore[reportInvalidTypeForm]
    found_by: Literal["tool", "model"] | None = None
    area: Literal["critical"] | None = None  # in an area critical for at least one persona

class Result(Strict):
    fail_when: list[FailRule] = []
    stop_at_first_fail: bool = False

class SiteFile(Strict):
    site: SiteInfo
    checks: list[Literal[CHECKS]] = Field(min_length=1)  # pyright: ignore[reportInvalidTypeForm]
    accessibility: Accessibility | None = None
    personas: list[str] = Field(min_length=1)
    pages_per_area: int = Field(3, ge=1)
    result: Result = Result()

    @model_validator(mode="after")
    def consistent(self):
        if "accessibility" in self.checks and self.accessibility is None:
            raise ValueError("checks has accessibility, so the file needs an accessibility section with its required "
                             "WCAG level")
        repeated = sorted({persona for persona in self.personas if self.personas.count(persona) > 1})
        if repeated:
            raise ValueError(f"a persona is listed twice: {', '.join(repeated)}")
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
