"""저장된 리포트 평가 문장에 지금의 D7(의료 낱말)을 다시 걸어 건수를 센다. LLM을 부르지 않는다.

    uv run python scripts/replay_d7.py

D7 낱말을 바꾸기 전후에 같은 명령을 돌려 비교한다(U10b). 문장은 출력하지 않는다.
"""

from flipfact import config
from flipfact.agent.verify import MEDICAL_WORDS
from flipfact.eval.normalize import configure_utf8_output
from flipfact.eval.report_run import load_records


def main() -> None:
    configure_utf8_output()
    for path in sorted(config.EVAL_RESULTS_DIR.glob("report/**/records.jsonl")):
        records = load_records(path.parent)
        drafts = [c.text for r in records for attempt in r.attempts for c in attempt]
        final = [c.text for r in records for c in r.final_claims if c.origin != "fixed"]
        evidence = list({e.id: e.text for r in records for e in r.evidence}.values())
        parts = (("초안 문장", drafts), ("최종 문장", final), ("근거 원문", evidence))
        counts = ", ".join(f"{name} D7 {_hits(texts)}/{len(texts)}" for name, texts in parts)
        print(f"{path.parent.as_posix()}: 케이스 {len(records)}, {counts}")


def _hits(texts: list[str]) -> int:
    return sum(bool(MEDICAL_WORDS.search(t)) for t in texts)


if __name__ == "__main__":
    main()
