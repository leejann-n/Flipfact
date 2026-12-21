# ruff: noqa: E501  (한국어 설명 줄 길이)
"""데모 예시 리포트를 만든다 (Phase 07 U4).

  기본(호출 없음): uv run python scripts/make_demo_examples.py            # 입력 목록과 비용 추정만 보여 준다
  실제 생성:       uv run python scripts/make_demo_examples.py --run      # 승인받은 뒤에만, 비용 상한 적용
  해시 채우기:     uv run python scripts/make_demo_examples.py --backfill-hash   # 호출 없음, 예전 파일용

- 입력은 `data/demo/specs.json`(직접 구성한 가상 성분 목록), 결과는 `data/demo/examples/<id>.json`이다.
- `--run`이 없으면 API를 부르지 않는다. `--run`이어도 한 번 실행의 비용이 `--max-cost-usd`를 넘을 것 같으면
  호출 전에 멈추고, LLM 설명이 없는 결과는 저장하지 않는다.
- 결과 JSON에는 모델·프롬프트 버전·코드 커밋·데이터 기준일·생성일·비용이 함께 저장된다.
- 코드를 커밋한 뒤 실행해야 커밋 SHA로 재현할 수 있다(커밋되지 않은 변경이 있으면 `git_dirty`가 참으로 남는다).
"""

import argparse
import json
import subprocess
import sys
from datetime import datetime

from flipfact import config
from flipfact.agent.factory import build_agent_deps
from flipfact.clients.llm_factory import build_real_llm
from flipfact.demo.build import (
    DemoGenerationError,
    GenerationEnvironment,
    estimate_cost,
    generate_example,
)
from flipfact.demo.examples import load_specs
from flipfact.demo.integrity import backfill_content_hash
from flipfact.observability.cost import BudgetGuard, CostMeter
from flipfact.service.factory import make_service_factory
from flipfact.service.ingredients import SqliteIngredientReader
from flipfact.service.limits import KST


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], check=True, capture_output=True, text=True, encoding="utf-8"
    ).stdout.strip()


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="데모 예시 리포트 생성")
    parser.add_argument("--run", action="store_true", help="실제 API를 부른다 (승인받은 뒤에만)")
    parser.add_argument("--max-cost-usd", type=float, default=config.DEMO_MAX_COST_USD)
    parser.add_argument("--only", help="이 id의 예시만")
    parser.add_argument(
        "--backfill-hash",
        action="store_true",
        help="해시가 없는 예전 예시 파일에 내용 해시를 채운다 (호출 없음, 한 번만)",
    )
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]

    if args.backfill_hash:
        return _backfill_hashes()
    specs = load_specs(config.DEMO_DIR / "specs.json")
    if args.only:
        specs = [s for s in specs if s.id == args.only]
    settings = config.get_settings()
    model, judge_model = settings.llm_model, settings.llm_judge_model
    unapproved = {model, judge_model} - config.LLM_MODELS_WITHOUT_CONFIRMATION
    if unapproved:
        print(
            f"기본 모델이 아닌 모델 {sorted(unapproved)}은 쓰지 않는다 (비용 보호).",
            file=sys.stderr,
        )
        return 2

    base = build_agent_deps(None, None)
    reader = SqliteIngredientReader(config.DB_PATH, base.checker)
    info = reader.data_info()
    if info is None:
        print("데이터 기준일(build_meta)을 읽지 못했다.", file=sys.stderr)
        return 2
    print(f"데이터 기준일 {info.snapshot} / {info.notice_no} (시행 {info.effective_date})")
    print(f"모델 {model} / 검증 {judge_model} / 비용 상한 ${args.max_cost_usd:.2f}\n")

    total_typical = total_worst = 0.0
    for spec in specs:
        estimate = estimate_cost(spec, base, model=model, judge_model=judge_model)
        total_typical += estimate.typical_usd
        total_worst += estimate.worst_usd
        print(f"[{spec.order}] {spec.id}: {spec.title}")
        print(f"    성분표: {spec.text}")
        if spec.profile.pregnant_or_nursing or spec.profile.allergies:
            print(
                f"    프로필: 임신·수유={spec.profile.pregnant_or_nursing}, 알레르기={spec.profile.allergies}"
            )
        print(
            f"    근거 {estimate.evidence_count}개, 초안 입력 약 {estimate.draft_input_tokens}토큰, "
            f"예상 ${estimate.typical_usd:.4f} (재시도 모두 쓴 최악 ${estimate.worst_usd:.4f})"
        )
    print(
        f"\n합계 예상 ${total_typical:.4f} / 최악 ${total_worst:.4f} / 실행 상한 ${args.max_cost_usd:.2f}"
    )
    if not args.run:
        print("[호출 없음] 실제 생성은 --run으로 한다.")
        return 0

    dirty = bool(_git("status", "--porcelain", "--", ".", ":(exclude)data/demo"))
    env = GenerationEnvironment(
        commit_sha=_git("rev-parse", "HEAD"), git_dirty=dirty, model=model, judge_model=judge_model
    )
    meter = CostMeter(datetime.now().strftime("%Y%m%d-%H%M%S"), config.LLM_CALL_LOG_PATH)
    guard = BudgetGuard(args.max_cost_usd)
    factory = make_service_factory(
        base,
        llm_builder=lambda: build_real_llm(model, max_output_tokens=config.DRAFT_MAX_OUTPUT_TOKENS),
        judge_builder=lambda: build_real_llm(
            judge_model, max_output_tokens=config.VERIFY_MAX_OUTPUT_TOKENS
        ),
    )
    out = config.DEMO_DIR / "examples"
    out.mkdir(parents=True, exist_ok=True)
    failed = 0
    for spec in specs:
        try:
            example = generate_example(
                spec, factory, meter, guard, info=info, env=env, today=datetime.now(KST).date()
            )
        except DemoGenerationError as error:
            failed += 1
            print(f"[실패] {error}", file=sys.stderr)
            continue
        (out / f"{spec.id}.json").write_text(
            example.model_dump_json(indent=2) + "\n", encoding="utf-8", newline="\n"
        )
        print(
            f"[저장] {spec.id}: 비용 ${example.generation.cost_usd:.5f}, 호출 {example.generation.llm_calls}회"
        )
    print(
        f"\n총 비용 ${meter.total_usd:.5f} (상한 ${args.max_cost_usd:.2f}, 호출 {len(meter.records)}회, 실패 {failed}건)"
    )
    return 1 if failed else 0


def _backfill_hashes() -> int:
    """해시 칸이 없는 파일만 채운다(호출 없음). 이미 있는 파일은 건드리지 않는다."""
    today = datetime.now(KST).date()
    for path in sorted((config.DEMO_DIR / "examples").glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if "content_sha256" in data["generation"]:
            print(f"[건너뜀] {path.name}: 이미 해시가 있다")
            continue
        updated = backfill_content_hash(data, today=today)
        path.write_text(
            json.dumps(updated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
        )
        print(
            f"[채움] {path.name}: {updated['generation']['content_sha256'][:12]}… ({updated['generation']['hash_basis']})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
