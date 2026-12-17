"""OCR 정답 만들기: 두 회사 모델의 초안을 성분 단위로 맞춰 보고, 다른 곳만 사람이 고른다 (ADR-028).

사람에게 묻는 선택지 외에는 아무것도 고치지 않는다. 두 초안이 같으면 그대로 정답이 된다.
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from difflib import SequenceMatcher

from PIL import Image
from pydantic import BaseModel
from rapidfuzz import fuzz

from flipfact import config
from flipfact.clients.llm import LLMRefusalError, LLMTruncatedError, estimate_tokens
from flipfact.clients.vision_llm import VisionClient
from flipfact.normalize.parser import parse_ingredients
from flipfact.observability.cost import cost_usd
from flipfact.ocr.preprocess import limit_long_edge, to_jpeg_bytes
from flipfact.ocr.section import extract_ingredient_section

Box = tuple[int, int, int, int]  # 왼쪽, 위, 오른쪽, 아래


class EstimateOffError(RuntimeError):
    """실제 입력 토큰이 추정과 크게 다르다. 남은 호출을 멈춘다."""


class Draft(BaseModel):
    image_id: str
    vendor: str
    model: str
    text: str
    input_tokens: int
    output_tokens: int
    estimated_input_tokens: int
    cost_usd: float


class Segment(BaseModel):
    """초안을 맞춘 한 구간. `options`가 없으면 두 초안이 같다."""

    names: tuple[str, ...] = ()
    options: tuple[str, str] | None = None
    before: str | None = None
    after: str | None = None
    position: int = 0  # 첫 초안에서 몇 번째 성분인지(1부터)


_COMMA = re.compile(r",(?!\d)")  # "1,2-헥산다이올"은 나누지 않는다
_PERCENT_BREAK = re.compile(r"(\d[ \t]*%)[ \t]*\r?\n")  # 함량 뒤 줄바꿈은 성분의 끝이다


def ingredient_names(text: str) -> list[str]:
    """파서 결과. 잘린 라벨 때문에 괄호 짝이 안 맞아 뭉친 이름은 쉼표에서 다시 나눈다."""
    names = []
    section = _PERCENT_BREAK.sub(r"\1, ", extract_ingredient_section(text))
    for token in parse_ingredients(section):
        name = token.text.lstrip("* ").split("*")[0].strip()  # "*"부터는 각주다
        if not name:
            continue
        parts = [p.strip() for p in _COMMA.split(name)]
        cut = any(p.count("(") != p.count(")") for p in parts)
        # 조각이 모두 길어야 나눈다. CI (77491, 77492)처럼 괄호 안의 짧은 나열은 한 이름이다
        long = all(len(p) >= config.OCR_GLUED_NAME_MIN_CHARS for p in parts)
        names += parts if len(parts) > 2 and cut and long else [name]
    return names


def _key(name: str) -> str:
    """대소문자·띄어쓰기·하이픈 차이는 같은 것으로 본다(줄 끝에서 "CHLO-/RIDE"로 끊긴다)."""
    return "".join(unicodedata.normalize("NFC", name).casefold().replace("-", "").split())


def align(a: Sequence[str], b: Sequence[str]) -> list[Segment]:
    matcher = SequenceMatcher(None, [_key(n) for n in a], [_key(n) for n in b], autojunk=False)
    opcodes = matcher.get_opcodes()
    # 앞뒤 문맥은 두 초안이 같은 이름에서만 가져온다(한쪽 답이 새지 않게)
    agreed = [i for tag, i1, i2, _, _ in opcodes if tag == "equal" for i in range(i1, i2)]
    segments: list[Segment] = []
    for tag, i1, i2, j1, j2 in opcodes:
        if tag == "equal":
            segments += [
                Segment(names=(min(a[i], b[j], key=len),), position=i + 1)  # 끊긴 표기보다 짧은 쪽
                for i, j in zip(range(i1, i2), range(j1, j2), strict=True)
            ]
            continue
        # 개수가 같은 바뀜은 하나씩, 나눔·합침·빠짐은 한 번에 묻는다
        pairs = (
            [(i, i + 1, j, j + 1) for i, j in zip(range(i1, i2), range(j1, j2), strict=True)]
            if i2 - i1 == j2 - j1
            else [(i1, i2, j1, j2)]
        )
        segments += [
            Segment(
                options=(", ".join(a[p:q]), ", ".join(b[r:s])),
                before=next((a[i] for i in reversed(agreed) if i < p), None),
                after=next((a[i] for i in agreed if i >= q), None),
                position=p + 1,
            )
            for p, q, r, s in pairs
        ]
    return segments


def resolve(segments: Sequence[Segment], choices: Mapping[int, str]) -> list[str]:
    """`choices`는 불일치 순번(0부터) → 고른 글. 빈 글은 "목록에 없음"이다. 빠진 답은 오류."""
    names: list[str] = []
    asked = 0
    for segment in segments:
        if segment.options is None:
            names += segment.names
            continue
        choice = choices[asked]
        asked += 1
        names += ingredient_names(choice) if choice else []
    return names


def draft_images(
    images: Sequence[tuple[str, Image.Image]],
    clients: Mapping[str, VisionClient],
    prompt: str,
    *,
    done: set[tuple[str, str]],
    save: Callable[[Draft], None],
    on_error: Callable[[str, str, Exception], None] | None = None,
) -> None:
    """큰 이미지부터 부른다(토큰 추정 오차가 가장 잘 드러난다). 답은 받는 즉시 저장한다."""
    for image_id, image in sorted(images, key=lambda x: -x[1].width * x[1].height):
        for vendor, client in clients.items():
            if (image_id, vendor) in done:
                continue
            sized = limit_long_edge(image, client.max_edge)  # 회사마다 받을 수 있는 크기가 다르다
            data = to_jpeg_bytes(sized, quality=config.OCR_JPEG_QUALITY)
            estimate = client.image_tokens(*sized.size) + estimate_tokens(prompt)
            try:
                text = client.read_text(data, prompt)
            except (LLMTruncatedError, LLMRefusalError) as error:
                if on_error is None:
                    raise
                on_error(image_id, vendor, error)  # 한 장의 실패로 남은 호출을 버리지 않는다
                continue
            usage = client.last_usage
            assert usage is not None
            save(
                Draft(
                    image_id=image_id,
                    vendor=vendor,
                    model=usage.model,
                    text=text,
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    estimated_input_tokens=estimate,
                    cost_usd=cost_usd(usage.model, usage.input_tokens, usage.output_tokens),
                )
            )
            gap = abs(usage.input_tokens - estimate)
            allowed = max(
                config.OCR_ESTIMATE_TOLERANCE_TOKENS,
                estimate * config.OCR_ESTIMATE_TOLERANCE_RATIO,
            )
            if gap > allowed:
                raise EstimateOffError(
                    f"{image_id} {usage.model}: 입력 토큰 "
                    f"추정 {estimate}, 실제 {usage.input_tokens}"
                )


def build_gold(
    segments: Sequence[Segment], choices: Mapping[int, str], truncated: Sequence[str]
) -> tuple[list[str], list[str]]:
    """(정답 성분, 그중 끝이 잘린 성분). 표시한 이름이 정답에 없으면 오타로 보고 멈춘다."""
    names = resolve(segments, choices)
    by_key = {_key(n): n for n in names}
    missing = [t for t in truncated if _key(t) not in by_key]
    if missing:
        raise ValueError(f"잘림 표시한 이름이 정답에 없다: {missing}")
    return names, [by_key[_key(t)] for t in truncated]


class Score(BaseModel):
    tp: int
    fp: int
    fn: int
    truncated_hit: int = 0
    truncated_total: int = 0

    @property
    def f1(self) -> float:
        total = 2 * self.tp + self.fp + self.fn
        return 2 * self.tp / total if total else 1.0


def score_names(
    predicted: Sequence[str], gold: Sequence[str], *, truncated: Sequence[str] = ()
) -> Score:
    """성분 글자 단위(대소문자·띄어쓰기 무시). 정규화를 거치는 채점은 U8에서 한다."""
    found = Counter(map(_key, predicted))
    expected = Counter(map(_key, gold))
    tp = sum((found & expected).values())
    return Score(
        tp=tp,
        fp=sum(found.values()) - tp,
        fn=sum(expected.values()) - tp,
        truncated_hit=sum((found & Counter(map(_key, truncated))).values()),
        truncated_total=len(truncated),
    )


def silver_segments(openai: Draft, anthropic: Draft) -> list[Segment]:
    """교차 실버 라벨 (ADR-031). 정해 둔 두 정답 모델의 초안만 받는다.

    비교 후보(RapidOCR, Haiku)의 출력이 정답에 섞이면 그 후보에게 유리해진다.
    """
    expected = (config.OCR_GOLD_OPENAI_MODEL, config.OCR_GOLD_ANTHROPIC_MODEL)
    if (openai.model, anthropic.model) != expected or openai.image_id != anthropic.image_id:
        raise ValueError(f"실버 라벨은 {expected}의 같은 사진 초안으로만 만든다")
    return align(ingredient_names(openai.text), ingredient_names(anthropic.text))


def disputed_count(segment: Segment) -> int:
    """불일치 자리에 있을 수 있는 성분 수(두 초안 중 많은 쪽)."""
    assert segment.options is not None
    return max([1, *(len(ingredient_names(o)) for o in segment.options if o)])


def score_against(predicted: Sequence[str], segments: Sequence[Segment]) -> Score:
    """실버 라벨 채점. 일치한 성분만 정답이고, 불일치 자리에 온 예측은 맞음도 틀림도 아니다.

    맞음·빠짐은 순서와 상관없이 센다. 정답에 없는 예측은 순서를 맞춰 보아 그 자리의 불일치 성분
    수까지만 눈감는다(ADR-031, ADR-032).
    """
    anchors: list[str] = []
    gaps = [0]  # gaps[i]: i번째 일치 성분 앞의 불일치 성분 수
    for segment in segments:
        if segment.options is None:
            anchors.append(segment.names[0])
            gaps.append(0)
        else:
            gaps[-1] += disputed_count(segment)
    found, expected = [_key(n) for n in predicted], [_key(n) for n in anchors]
    opcodes = SequenceMatcher(None, found, expected, autojunk=False).get_opcodes()
    matched = _matched_positions(found, expected, opcodes)
    fp = 0
    used: set[int] = set()
    for tag, i1, i2, j1, j2 in opcodes:
        if tag == "equal":
            continue
        allowed = sum(gaps[j] for j in range(j1, j2 + 1) if j not in used)
        used.update(range(j1, j2 + 1))
        fp += max(0, sum(i not in matched for i in range(i1, i2)) - allowed)
    return Score(tp=len(matched), fp=fp, fn=len(expected) - len(matched))


def _matched_positions(
    found: Sequence[str], expected: Sequence[str], opcodes: Sequence[tuple]
) -> set[int]:
    """정답과 짝지어진 예측의 위치. 순서대로 맞은 것을 먼저, 남은 것은 순서와 상관없이 짝짓는다."""
    matched = {i for tag, i1, i2, _, _ in opcodes if tag == "equal" for i in range(i1, i2)}
    left = Counter(expected) - Counter(found[i] for i in matched)
    for i, name in enumerate(found):
        if i not in matched and left[name] > 0:
            left[name] -= 1
            matched.add(i)
    return matched


class SilverGaps(BaseModel):
    disputed: int  # 채점에서 빠진 불일치 구간 수
    missed: list[str]  # 기준 정답에는 있는데 실버 라벨에 없는 성분
    wrong: list[str]  # 두 모델이 똑같이 읽었지만 기준 정답에 없는 성분
    missed_truncated: list[str]


def silver_gaps(
    segments: Sequence[Segment], gold: Sequence[str], *, truncated: Sequence[str] = ()
) -> SilverGaps:
    agreed = [s.names[0] for s in segments if s.options is None]
    kept = Counter(map(_key, agreed))
    expected = Counter(map(_key, gold))
    lost, extra = expected - kept, kept - expected
    missed = [n for n in gold if _key(n) in lost]
    cut = {_key(t) for t in truncated}
    return SilverGaps(
        disputed=sum(s.options is not None for s in segments),
        missed=missed,
        wrong=[n for n in agreed if _key(n) in extra],
        missed_truncated=[n for n in missed if _key(n) in cut],
    )


def decision_row(image_id: str, item: Mapping, answer: Mapping) -> dict[str, str | int]:
    """사람이 고른 답 한 건. 답을 얻은 방법(`source`)은 반드시 적는다."""
    drafted = dict(zip(item["vendors"], item["choices"], strict=True))
    choice = answer["choice"]
    if choice in (1, 2):
        kind, value = item["vendors"][choice - 1], item["choices"][choice - 1]
    elif choice in ("typed", "absent", "unreadable"):
        kind, value = choice, answer.get("value", "")
    else:
        raise ValueError(f"알 수 없는 답: {choice}")
    return {
        "image_id": image_id,
        "item": item["item"],
        "kind": kind,
        "value": value,
        "draft_openai": drafted["openai"],
        "draft_anthropic": drafted["anthropic"],
        "seconds": answer.get("seconds", ""),
        "source": answer["source"],
        "flags": answer.get("flags", ""),
    }


def locate_line(lines: Sequence[tuple[Box, str]], terms: Sequence[str]) -> Box | None:
    """사람이 볼 위치를 찾는다. 성분 이름이 가장 많이 겹치는 줄의 상자. 못 찾으면 None."""
    keys = [_key(t) for t in terms if t]
    best, best_length = None, config.OCR_LOCATE_MIN_CHARS - 1
    for box, text in lines:
        line = _key(text)
        length = sum(
            len(k) for k in keys if fuzz.partial_ratio(k, line) >= config.OCR_LOCATE_MIN_SCORE
        )
        if length > best_length:
            best, best_length = box, length
    return best
