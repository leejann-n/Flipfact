[![CI](https://github.com/leejann-n/Flipfact/actions/workflows/ci.yml/badge.svg)](https://github.com/leejann-n/Flipfact/actions/workflows/ci.yml)

# FlipFact

> **Flip it. Get the facts.** — 뒤집으면, 팩트가 보인다
>
> 화장품을 뒤집어 전성분표를 찍으면, 식약처 규정과 성분사전을 근거로
> 내 피부에 맞는지 알려주는 AI 에이전트

## 시작하기 (개발자용)

1. VS Code에서 이 폴더를 열고 터미널에서 `claude`를 실행한다.
2. 첫 메시지로 아래 내용을 보낸다.
   > CLAUDE.md와 docs/ 폴더를 읽고 프로젝트를 파악해줘. 이해한 내용을 5줄로 요약하고, 기획에서 애매하거나 위험해 보이는 점이 있으면 알려줘.
3. 이후에는 `/phase 00`부터 차례로 진행하고, 세션을 끝낼 때마다 `/wrap`을 실행한다.

| 명령 | 용도 |
|---|---|
| `/phase NN` | Phase 시작 (계획 제시 → 승인 → 구현) |
| `/wrap` | 테스트, 진행 기록, 커밋 메시지 제안 |
| `/eval-compare <suite>` | 변경 전후 평가 비교 |
| `/review` | 면접관 관점 코드 리뷰 |
| `/adr <주제>` | 설계 결정 기록 |
| `/interview` | 면접 예상 질문 생성 |

## 개발 환경 문제 해결

### uv가 다운로드 중 `invalid peer certificate: UnknownIssuer`로 실패한다

- **증상:** `uv python install 3.12`, `uv sync` 등에서 `client error (Connect)`, `invalid peer certificate: UnknownIssuer`가 난다.
- **원인:** 백신이나 회사·학교 네트워크가 HTTPS 통신을 중간에서 가로채며 자체 인증서를 끼워 넣는 환경이다. uv는 기본으로 내장 인증서 목록을 쓰는데 그 목록에 이 인증서가 없어서 연결을 거부한다.
- **해결:** Windows 인증서 저장소를 쓰도록 한다. 한 번만 쓰려면 `--system-certs` 플래그를 붙인다.
  ```powershell
  uv python install 3.12 --system-certs
  uv sync --system-certs
  ```
  매번 붙이기 번거로우면 사용자 환경 변수로 등록한다. (`uv sync --help`의 `[env: UV_SYSTEM_CERTS=]`로 확인한 이름이다. 등록 후에는 터미널을 새로 열어야 적용된다.)
  ```powershell
  [Environment]::SetEnvironmentVariable('UV_SYSTEM_CERTS', '1', 'User')
  ```
- **주의:** `--allow-insecure-host` 등으로 인증서 검증을 끄지 않는다. 내려받는 파일의 무결성 검증을 포기하는 것이다.
- 예전 플래그 `--native-tls`는 deprecated이므로 `--system-certs`를 쓴다.

🚧 개발 중입니다. 완성 후 이 README는 Phase 13에서 포트폴리오용으로 다시 작성합니다.

포트폴리오 README에 들어갈 내용(Phase 13 체크리스트):
- [ ] 데모 GIF와 배포 링크
- [ ] 한 줄 소개와 해결하는 문제
- [ ] 아키텍처 다이어그램
- [ ] 핵심 설계 결정 3가지 (ADR 링크)
- [ ] 평가 결과 표와 개선 히스토리 그래프
- [ ] 대표 실패 사례와 해결 과정
- [ ] 기술 스택
- [ ] 로컬 실행 방법
- [ ] 한계와 면책, 데이터 출처·기준일

## 파일 인코딩 규칙

- 모든 텍스트 파일은 **BOM 없는 UTF-8, 줄바꿈 LF**다. (`.editorconfig`, `.gitattributes`)
- **예외 1개**: `data/eval/regulation_parse/*.csv`(별표 파싱 대조 시트)는 **BOM이 있는 UTF-8(utf-8-sig)** 이다.
  사람이 엑셀로 열어 판정을 적는 파일이라, BOM이 없으면 엑셀에서 한글이 깨진다.
  엑셀에서 저장할 때는 "CSV UTF-8(쉼표로 분리)"를 고른다.
- 코드로 이 시트를 읽을 때는 `encoding="utf-8-sig"`를 쓴다.
