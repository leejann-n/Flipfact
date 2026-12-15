"""매처를 순서대로 시도하는 파이프라인. 앞 단계가 찾으면 뒤 단계는 보지 않는다."""

from typing import Protocol

from flipfact.normalize.models import MatchResult


class Matcher(Protocol):
    stage: str

    def match(self, raw: str) -> MatchResult | None: ...


class NormalizationPipeline:
    def __init__(self, matchers: list[Matcher]) -> None:
        self.matchers = matchers

    def match(self, raw: str, alternatives: tuple[str, ...] = ()) -> MatchResult:
        """단계 순서대로 시도한다. 한 단계 안에서는 원문을 먼저, 그다음 `/` 대안 이름을 시도한다."""
        for matcher in self.matchers:
            for candidate in (raw, *alternatives):
                result = matcher.match(candidate)
                if result is not None:
                    return result.model_copy(update={"raw": raw})
        return MatchResult(raw=raw, ingredient_id=None, stage="none", score=0.0)
