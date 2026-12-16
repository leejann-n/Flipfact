# ruff: noqa: E501  (한국어 설명 줄 길이)
"""리포트 평가 케이스 30건을 만든다 (ADR-025). LLM을 쓰지 않지만 DB·임베딩 모델이 필요하다(로컬 전용).

    uv run python scripts/make_report_cases.py

하는 일: ① 별표·지식 문서·마스터에서 후보 토큰을 뽑고 ② 후보 하나씩 실제 분석을 돌려 선언과 같은지 확인하고
(다르면 버리고 `report_recipe_rejects.csv`에 이유를 남긴다) ③ 30건을 조립해 케이스 전체를 다시 검증한 뒤
④ dev/test 파일과 분할 기록을 쓴다. 시드가 같고 데이터가 같으면 같은 파일이 나온다.
"""

import csv
import json
import random
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

import yaml

from flipfact import config
from flipfact.agent.evidence import build_evidence
from flipfact.agent.factory import build_agent_deps
from flipfact.agent.tools import check_tokens, extract_tokens, normalize_tokens, retrieve_knowledge
from flipfact.analyze import Analysis
from flipfact.eval.report_cases import ExpectedHit, ReportCase, validate_case
from flipfact.eval.report_recipes import (
    Candidate,
    annex_candidates,
    assemble_cases,
    color_candidates,
    legacy_spelling,
    salt_candidates,
    split_pool,
)
from flipfact.regulation.index import load_master_names, load_rules

# 풀마다 검증을 통과한 후보를 이만큼 모은다(분할 6:4 뒤에도 필요한 수보다 넉넉하게).
WANTED = {"restricted": 30, "prohibited": 20, "conditional": 20, "salt": 20, "legacy": 20}
FILLER_WANTED = 30
# 규정에 걸리지 않을 것으로 보이는 흔한 성분. 실제로 걸리면 검증에서 빠진다.
FILLER_NAMES = [
    "정제수", "글리세린", "부틸렌글라이콜", "1,2-헥산다이올", "녹차추출물", "하이알루로닉애씨드", "올리브오일",
    "소듐하이알루로네이트", "라우릴글루코사이드", "세테아릴글루코사이드", "세테아릴알코올", "약모밀추출물",
    "해바라기씨오일", "시어버터", "덱스트린", "스쿠알란", "글리세릴스테아레이트", "잔탄검", "폴리쿼터늄-10",
    "데실글루코사이드", "나이아신아마이드", "아데노신", "판테놀", "알란토인", "베타인", "트레할로오스",
    "카보머", "다이메티콘", "세틸알코올", "스테아릭애씨드", "알로에베라잎추출물", "병풀추출물", "마치현추출물",
    "자일리톨", "프로판다이올", "글라이세릴카프릴레이트", "에틸헥실글리세린", "아르기닌", "소듐클로라이드",
    "시트릭애씨드",
]  # fmt: skip
FAMILY_TOKENS = ["rose ketones", "로즈 케톤"]


class Analyzer:
    def __init__(self) -> None:
        self.deps = build_agent_deps(None, None)

    def __call__(self, text: str) -> Analysis:
        tokens = extract_tokens(text)
        matches = normalize_tokens(tokens, self.deps.normalizer)
        analysis = check_tokens(tokens, matches, self.deps.checker)
        return retrieve_knowledge(analysis, self.deps.retriever)


def check_candidate(
    analyze: Analyzer, candidate: Candidate, *, need_knowledge: bool = False
) -> list[str]:
    """후보 토큰 하나만 넣어 분석했을 때 선언과 같은가. 다른 점의 목록(같으면 빈 목록)."""
    case = ReportCase(
        id="dev-000",
        kind="general",
        ingredients_text=candidate.text,
        expected_tokens=[candidate.expected()],
    )
    analysis = analyze(candidate.text)
    problems = validate_case(case, analysis)
    if need_knowledge and not any(e.source_type == "knowledge" for e in build_evidence(analysis)):
        problems.append(f"'{candidate.text}': 지식 근거가 없다")
    return problems


def collect(
    analyze: Analyzer,
    candidates: Sequence[Candidate],
    wanted: int,
    rejects: list[tuple[str, str, str]],
    *,
    need_knowledge: bool = False,
) -> list[Candidate]:
    """섞인 순서대로 검증해 `wanted`개를 모은다. 선언과 다른 후보는 이유와 함께 `rejects`에 남긴다."""
    order = list(candidates)
    random.Random(config.REPORT_EVAL_SEED).shuffle(order)
    good: list[Candidate] = []
    for candidate in order:
        if len(good) >= wanted:
            break
        problems = check_candidate(analyze, candidate, need_knowledge=need_knowledge)
        if problems:
            rejects.append((candidate.pool, candidate.text, " | ".join(problems)))
        else:
            good.append(candidate)
    return good


def family_candidates(rules_by_id: dict[str, str]) -> list[Candidate]:
    """계열명 토큰의 선언은 수작업 표(`ingredient_families.csv`)의 구성원 전부다."""
    with config.FAMILIES_PATH.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    out = []
    for alias in FAMILY_TOKENS:
        members = [r["member_rule_id"] for r in rows if r["family_alias"] == alias]
        hits = tuple(ExpectedHit(source_id=rules_by_id[m], confidence="possible") for m in members)
        out.append(Candidate(alias, "family", "possible", hits))
    return out


def knowledge_names() -> list[str]:
    paths = sorted(Path(config.KNOWLEDGE_DIR).glob("*.yaml"))
    return [yaml.safe_load(p.read_text(encoding="utf-8"))["name_ko"] for p in paths]


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    rules = load_rules(config.DB_PATH)
    annex = annex_candidates(rules)
    analyze = Analyzer()
    rejects: list[tuple[str, str, str]] = []

    # 지식 문서가 있는 성분(K 근거가 나오는 토큰)을 먼저 뽑고, 다른 풀에서는 뺀다(분할 간 겹침 방지).
    documented = set(knowledge_names())
    with_docs = [Candidate(c.text, "k", c.status, c.hits) for c in annex if c.text in documented]
    pools = {"k": collect(analyze, with_docs, 40, rejects, need_knowledge=True)}
    taken = {c.text for c in pools["k"]}

    families = family_candidates({r.id: r.source_id for r in rules})
    pools["family"] = collect(analyze, families, len(families), rejects)
    taken |= {c.text for c in pools["family"]}

    pools["salt"] = collect(
        analyze, [c for c in salt_candidates(rules) if c.text not in taken], WANTED["salt"], rejects
    )
    taken |= {c.text for c in pools["salt"]}
    for name in ("conditional", "prohibited", "restricted"):
        source = [c for c in annex if c.pool == name and c.text not in taken]
        pools[name] = collect(analyze, source, WANTED[name], rejects)
        taken |= {c.text for c in pools[name]}

    pools["color"] = collect(analyze, color_candidates(), 6, rejects)
    master = sorted(set(load_master_names(config.DB_PATH).values()))
    legacy = [
        Candidate(old, "legacy", "unchecked")
        for name in master
        if (old := legacy_spelling(name)) is not None and len(old) <= 25
    ]
    pools["legacy"] = collect(analyze, legacy, WANTED["legacy"], rejects)

    fillers = collect(
        analyze,
        [Candidate(n, "filler", "no_hit") for n in FILLER_NAMES if n not in taken],
        FILLER_WANTED,
        rejects,
    )
    print("검증 통과 후보:", {k: len(v) for k, v in pools.items()}, "채움", len(fillers))

    split_pools = {}
    for name, pool in pools.items():
        dev, test = split_pool(pool, seed=config.REPORT_EVAL_SEED)
        split_pools[name] = {"dev": dev, "test": test}
    cases = assemble_cases(split_pools, [c.text for c in fillers])

    failures = {c.id: p for c in cases if (p := validate_case(c, analyze(c.ingredients_text)))}
    if failures:
        for case_id, problems in failures.items():
            print(case_id, problems)
        raise SystemExit("조립한 케이스가 선언과 다르다. 파일을 쓰지 않는다.")
    write_outputs(cases, rejects)


def write_outputs(cases: Sequence[ReportCase], rejects: Sequence[tuple[str, str, str]]) -> None:
    base = Path(config.NORMALIZE_EVAL_DIR)
    split_ids = {}
    for split in ("dev", "test"):
        chosen = [c for c in cases if c.id.startswith(f"{split}-")]
        split_ids[split] = [c.id for c in chosen]
        lines = "".join(json.dumps(c.model_dump(), ensure_ascii=False) + "\n" for c in chosen)
        (base / split / config.REPORT_CASES_FILE).write_text(lines, encoding="utf-8", newline="\n")
    summary = {
        "seed": config.REPORT_EVAL_SEED,
        "ids": split_ids,
        "kinds": {
            s: dict(Counter(c.kind for c in cases if c.id.startswith(f"{s}-")))
            for s in ("dev", "test")
        },
    }
    config.REPORT_SPLIT_PATH.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    with config.REPORT_RECIPE_REJECTS_PATH.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["pool", "token", "problems"])
        writer.writerows(rejects)
    print(
        f"케이스 {len(cases)}건 저장 (dev {len(split_ids['dev'])}, test {len(split_ids['test'])}), 버린 후보 {len(rejects)}개"
    )


if __name__ == "__main__":
    main()
