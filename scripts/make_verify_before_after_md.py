# ruff: noqa: E501  (한국어 문서 줄 길이)
"""verify 로그의 실제 catch 사례를 시도 전 문장과 최종 문장으로 나란히 놓은 문서를 만든다.

실행: uv run python scripts/make_verify_before_after_md.py
- 문장은 `data/processed/verify_log.jsonl`(시도 중 걸린 문장)과 당시 CLI 출력(최종 문장)에서 **그대로** 가져온다.
  고치거나 요약하지 않는다. 로그와 출력 파일(run 기록)이 없으면 만들 수 없다(둘 다 gitignore 대상).
- 외부 호출은 하지 않는다.
"""

import difflib
import json
import sys
from pathlib import Path

LOG = Path("data/processed/verify_log.jsonl")
OUT = Path("docs/assets/04_verify_before_after.md")
RUN_D = "20261216-145340"  # 예시 2번 (D8, D1·D6)
RUN_L = "20261216-150414"  # 예시 3번 (L1)


def read_final_claims(output_file: Path) -> list[str]:
    """CLI 출력의 '설명' 절 문장들(각주 표시 포함, 앞의 '- ' 제외)."""
    lines = output_file.read_text(encoding="utf-8").splitlines()
    start = lines.index("■ 설명 (각주는 아래 근거 목록의 id)") + 1
    end = lines.index("■ 근거 목록")
    return [line[2:] for line in lines[start:end] if line.startswith("- ")]


def rounds(run_id: str) -> dict[int, dict]:  # type: ignore[type-arg]
    rows = [json.loads(line) for line in LOG.read_text(encoding="utf-8").splitlines()]
    return {r["attempt"]: r for r in rows if r["run_id"] == run_id and r["event"] == "verify"}


def strip_marks(text: str) -> str:
    return text.rsplit(" [", 1)[0]


def main(out2: Path, out3: Path) -> None:
    d = rounds(RUN_D)
    l = rounds(RUN_L)  # noqa: E741
    final_d, final_l = read_final_claims(out2), read_final_claims(out3)
    d8 = d[1]["issues"][0]
    d1 = [i for i in d[2]["issues"] if i["code"] == "D1"]
    d6 = [i for i in d[2]["issues"] if i["code"] == "D6"][0]
    l1 = {i["claim_index"]: i for i in l[1]["issues"]}
    assert d8["code"] == "D8" and len(d1) == 2
    # 최종 문장 중 대응 문장(내 판단): 가능성 근거 R3의 함량 문장 / L1이 거부한 4개와 같은 위치의 문장
    final_h2o2 = next(
        c
        for c in final_d
        if "비고에는 기타 제품에는 사용금지라고 적혀 있다. 해당 가능성이 있어" in c
    )
    pair_l = {i: final_l[i] for i in l1}
    same_pos = strip_marks(pair_l[5])
    before5 = l1[5]["claim_text"]
    diff = [
        (op, before5[a:b], same_pos[c:e])
        for op, a, b, c, e in difflib.SequenceMatcher(None, before5, same_pos).get_opcodes()
        if op != "equal"
    ]
    # 계산한 차이가 예상한 두 곳과 같을 때만 문장으로 풀어 쓴다. 다르면 문서를 만들지 않는다.
    assert diff == [("insert", "", "금지 항목 "), ("delete", " 항목", "")], diff
    diff_text = "최종 문장에는 `금지 항목 `이 추가됐고, 시도 1 문장에 있던 ` 항목`(`'…dl-리모넨' 항목에도`의 `항목`)이 빠졌다"
    md = (
        f"""# verify가 잡은 문제: 시도 전후 문장 비교 (Phase 04)

실제 호출(Haiku 5.5)에서 verify 노드가 문장을 거르고 재시도를 일으킨 **자연 발생** 사례다. 유도한 것은 없다.
문장은 `data/processed/verify_log.jsonl`과 당시 CLI 출력에 있는 것을 **그대로** 옮겼다(고치거나 요약하지 않음).
이 문서는 `scripts/make_verify_before_after_md.py`가 만든다.

**읽는 법과 한계**
- 로그에는 **검사에 걸린 문장만** 있다. 그 시도의 나머지 문장과 시도 전체 초안은 남아 있지 않다. 그래서 "시도 문장 → 최종 문장" 짝은 로그가 이어 준 것이 아니라 **내가 내용으로 짝지은 것**이다(표에 "짝지음(판단)"이라고 표시했다).
- 문장 번호는 0부터 센 위치다(로그의 `claim_index`).
- 각 사례는 한 번의 실행이다. 검사가 얼마나 잘 잡는지(재현율·오탐률)를 보여 주는 자료가 아니다(평가는 Phase 05).
- 검사 코드 의미: D8 가능성 근거를 확인 필요 표현 없이 인용, D1 source_id 없음, D6 인용 근거에 없는 숫자, L1 LLM 검사(judge)가 근거와 맞지 않는다고 판정.

## 사례 1. 결정적 검사 D8 (예시 2번, run `{RUN_D}`, 프롬프트 v2)

예시 성분표: `정제수, p-페닐렌디아민, 하이드로젠퍼옥사이드, 황색4호`. 하이드로젠퍼옥사이드는 성분 마스터의 이명으로 별표 2 `과산화수소 및 과산화수소 생성물질`에 닿은 **해당 가능성(확인 필요)** 항목이다(근거 R3, `possible`).

### 시도 1: D8이 문장 {d8["claim_index"]}을 잡았다 → 재시도

| 시도 1 문장 (로그 그대로) | 잡은 검사 | 이유 |
|---|---|---|
| {d8["claim_text"]} | D8 | {d8["message"]} |

**왜 문제인가**: R3의 근거는 "같은 성분인지 확인이 필요하다"는 가능성이다. 이 문장은 R3를 인용하면서 가능성 표시 없이 하이드로젠퍼옥사이드에 대한 사실처럼 읽힌다. 규칙은 "가능성 근거를 인용한 문장은 확인 필요 표현을 가져야 한다"이고, 이 문장에는 `확인이 필요`·`가능성` 같은 표현이 없었다. 첫 실제 출력(수정 전)에서 사람이 찾은 문제(#1)와 같은 유형이다. 이때 LLM 검사는 아직 호출되지 않았다(결정적 검사에 걸리면 비용을 아끼려고 LLM 검사를 건너뛴다).

### 시도 2: D1·D6이 문장 둘을 잡았다 → 재시도

| 시도 2 문장 (로그 그대로) | 잡은 검사 | 이유 |
|---|---|---|
| {d1[0]["claim_text"]} | D1 | {d1[0]["message"]} |
| {d1[1]["claim_text"]} | D1, D6 | {d1[1]["message"]} / {d6["message"]} |

**왜 문제인가**: 두 문장은 근거 목록에 없는 성분(정제수, 황색4호)에 대해 쓴 것이라 인용할 근거가 없다. 프롬프트가 "근거 목록에 없는 성분은 언급하지 않는다"고 했는데 어긴 것이다(D8 피드백을 받은 재작성에서 새로 생겼다). D6은 문장 속 "황색4호"의 `4`를 인용한 근거에 없는 숫자로 센 것이라, 이 경우 D1과 같은 문장을 중복으로 걸었을 뿐 별도 정보는 없다. 황색4호는 코드가 만든 고정 섹션의 `□` 줄에 "색소라 검사 범위 밖"으로 따로 나오고, 정제수는 요약의 "별표에서 찾지 못한 토큰" 수에 들어간다. 그래서 설명 문장에서 빠져도 정보가 사라지지 않는다.

### 시도 3: 통과 (검사 코드 없음, LLM 검사 실행)

**최종 문장 중 대응 문장 (짝지음(판단))**

| 시도 1의 걸린 문장 | 최종 문장 |
|---|---|
| {d8["claim_text"]} | {final_h2o2} |

시도 2의 두 문장은 최종 리포트에 대응하는 문장이 없다(삭제됐다). 최종 리포트의 하이드로젠퍼옥사이드 문장은 아래 세 개이며, 셋 다 `가능성`이나 `확인이 필요`를 담고 있다.

{chr(10).join("- " + c for c in final_d if "하이드로젠퍼옥사이드" in c)}

실행 기록: 초안 3회, 검증(LLM 검사) 1회, 추정 비용 $0.00333.

## 사례 2. LLM 검사 L1 (예시 3번, run `{RUN_L}`, 프롬프트 v3)

예시 성분표: `정제수, 메탄올, 하이드로퀴논, d-리모넨, 사프롤, 티타늄디옥사이드 (CI 77891)`. 시도 1에서 결정적 검사 D1~D9는 모두 통과했고 LLM 검사가 문장 4개를 거부했다 → 재시도. 시도 2는 결정적 검사와 LLM 검사 모두 통과했다.

### 거부된 4문장과 최종 문장 (짝지음(판단): 같은 번호이고 내용이 대응한다)

| 문장 | 시도 1 (로그 그대로) | judge의 이유 (로그 그대로) | 최종 문장 |
|---|---|---|---|
"""
        + "\n".join(
            f"| {i} | {l1[i]['claim_text']} | {l1[i]['message']} | {strip_marks(pair_l[i])} |"
            for i in sorted(l1)
        )
        + f"""

### 거부가 맞았나

- **문장 4, 6, 9는 근거와 비교했을 때 거부가 타당해 보인다(내 판단, 측정한 것은 아님).** 이 문장들이 인용한 R3·R4·R5는 "확정, 조건부 금지"인데, 문장은 "해당 가능성이 있어 확인이 필요하다"고 써서 근거보다 약하게(다르게) 말했다. 프롬프트 v2·v3의 "가능성 근거 문장에 확인 필요 표현을 넣으라"는 지시가 확정 근거까지 번진 부작용으로 보인다. 최종 문장은 "이 조건은 전성분표로 판단할 수 없다"까지만 쓴다.
- **문장 5는 일관성 문제가 있다.** CAS 번호가 일치하여 dl-리모넨 항목에도 해당한다는 문장을 judge가 시도 1에서는 거부했고, 거의 같은 문장을 시도 2에서는 통과시켰다. 두 문장은 **같지 않다.** 글자 단위 비교로 계산한 차이는 두 곳뿐이다: {diff_text}.

  거부 이유도 구체적이지 않다. 로그의 이유는 위 표에 있는 그대로 "…문장은 d-리모넨이 dl-리모넨 항목에 해당한다고 단정하며 근거의 확정 판단과 정확히 일치하지 않는 점을 확인할 수 없다"인데, 근거 R4는 "확정"이라 문장의 단정은 근거와 같은 강도다. 그래서 시도 1의 거부는 부당했을 가능성이 있다(내 판단이고, 어느 쪽이 맞는지 사람이 라벨을 달아 확인한 것은 아니다). 이것만으로 judge의 오탐률이나 일관성을 말할 수는 없다. 한 번의 실행에서 한 문장이다. 같은 문장을 반복해서 판정시키는 일관성 측정과 사람 라벨과의 일치도 측정은 **Phase 05의 judge 신뢰도 과제**다(초안과 judge가 같은 계열 모델이라는 한계도 함께, ADR-019).
- 재시도는 문장 4, 6, 9 때문에도 일어났을 것이므로, 문장 5의 거부가 재시도 비용을 늘렸다고는 말할 수 없다(재시도 비용은 초안 1회 + 검증 1회, 이 실행 전체 추정 비용 $0.00413). 문장 4, 6, 9는 재시도로 고쳐졌다.

## 이 사례들에서 얻은 것

| | 잡은 검사 | 결정적? | 잡은 것 | 한계 |
|---|---|---|---|---|
| 사례 1 시도 1 | D8 | 예 | 가능성 근거를 확정처럼 쓴 문장 | 함량만 말하는 문장에도 표현을 요구해 재시도가 늘 수 있다(엄격함 유지로 결정) |
| 사례 1 시도 2 | D1(+D6) | 예 | 근거 없는 성분 언급 | D6은 이 경우 D1의 중복이다 |
| 사례 2 시도 1 | L1 | 아니오(LLM) | 근거보다 약하게 쓴 문장 3개(타당해 보임) + 같은 문장을 다르게 판정한 1개 | 일관성 미측정, 같은 계열 모델 편향 가능 |

결정적 검사는 같은 입력에 같은 결과를 주지만 낱말 규칙이라 놓치는 유형이 있고, judge는 의미를 보지만 판정이 흔들릴 수 있다. 그래서 verify는 결정적 검사를 먼저, judge를 나중에 둔 구조다(ADR-019).
"""
    )
    OUT.write_text(md, encoding="utf-8", newline="\n")
    print(f"{OUT} 저장")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
