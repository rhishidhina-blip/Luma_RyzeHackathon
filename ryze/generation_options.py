"""Request-scoped generation controls; defaults preserve the original pipeline."""
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True)
class GenerationOptions:
    questions: str = "standard"
    length: str = "source"
    languages: tuple[str, ...] = ("en", "es")

    def __post_init__(self):
        if self.questions not in {"light", "standard", "extended"}:
            raise ValueError("Choose light, standard or extended practice.")
        if self.length not in {"source", "brief", "regular", "detailed"}:
            raise ValueError("Choose a supported lesson length.")
        if (not self.languages or len(set(self.languages)) != len(self.languages)
                or any(tag not in {"en", "es", "ta", "ar", "uk"} for tag in self.languages)):
            raise ValueError("Select one or more supported lesson languages.")

    @property
    def question_count(self):
        return {"light": 2, "standard": 3, "extended": 5}[self.questions]

    @classmethod
    def from_data(cls, data):
        languages = data.get("languages", ["en"])
        if not isinstance(languages, (tuple, list)) or not all(isinstance(x, str) for x in languages):
            raise ValueError("Select lesson languages from the available choices.")
        return cls(data.get("questions", "standard"), data.get("length", "source"), tuple(languages))


current_options = ContextVar("luma_generation_options", default=GenerationOptions())
