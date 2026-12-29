# FlipFact MCP 서버

Claude Desktop 같은 MCP 클라이언트에서 FlipFact의 성분 조회와 규정 검사를 쓰는 방법입니다.
서버는 내 컴퓨터에서 실행되고, **유료 LLM API를 부르지 않으며 입력을 저장하지 않습니다.**

## ⚠️ 먼저 읽어 주세요: MCP로 쓸 때의 한계

웹 화면과 달리, 대화하는 AI(Claude)가 FlipFact 바깥에 있습니다. 그래서 다음은 **보장할 수 없습니다.**

- **의료 안내는 Claude가 질문을 넘겨줄 때만 작동합니다.** 질환·임신·수유·약물 질문을 감지하는 장치는
  도구가 받은 `question`(검색은 `query`)만 봅니다. Claude가 질문을 넘기지 않으면 안내가 붙지 않습니다.
- **Claude가 자기 말로 덧붙이는 것은 막을 수 없습니다.** 도구 결과에 없는 의학적 설명이나 "괜찮다"는
  말을 하거나, 출처를 빼고 요약할 수 있습니다. 서버는 그러지 말라고 요청할 뿐입니다.
- 피부 질환, 임신·수유, 약물에 대한 판단은 **의사·약사와 상의하세요.** 답에 붙은 설명이 의심스러우면
  도구 호출 결과(출처 ID와 링크)를 직접 펼쳐 확인하세요.

### 실제로 있었던 일 (2026-12-24)

Claude Desktop에서 성분표 규정 검사를 요청하자, Claude는 도구를 부른 뒤 답에 **리모넨의 알레르기 유발성분
표시 기준(농도 수치)**을 덧붙였습니다. 도구 결과에는 그 내용이 없습니다. 같은 성분표의 결과에 있는 것은
별표 1의 조건부 금지 항목(과산화물가 조건)과 성분 정의 문서뿐이고, "알레르기"라는 말은 한 번도 나오지
않습니다. 이때 Claude는 "제가 알기로", "이번에 조회하지 않았으니 별도로 확인하세요"라고 **스스로
밝혔지만**, 늘 그럴 것이라고 보장할 수 없습니다. FlipFact는 이 표시 기준을 자료로 갖고 있지 않으므로
그 수치는 **FlipFact가 확인한 것이 아닙니다.** 또 답은 출처를 아래에 고시 단위로 모아 적었고 항목마다의
`source_id`는 보여 주지 않았습니다.

![Claude Desktop의 도구 호출과 답변](assets/10_mcp_tool_call.png)

그 밖의 한계는 웹과 같습니다. 성분표로는 함량을 알 수 없고, "별표에서 찾지 못함"은 안전하다는 뜻이
아닙니다.

## 도구

| 이름 | 하는 일 | 입력 |
|---|---|---|
| `check_regulations` | 성분표를 식약처 금지·제한 성분 규정과 대조 | `text`, `question`, `allergies`, `pregnant_or_nursing` |
| `normalize_ingredients` | 성분 이름을 식약처 사전의 성분에 연결 | `text`, `question` |
| `search_ingredient_knowledge` | 성분 하나의 공식 근거 문서 검색 | `ingredient`, `query` |
| `check_routine` | 여러 제품의 주의사항 안내, 통념 확인, 반응 기록 분석 | `products`, `allergies`, `pregnant_or_nursing`, `question` |
| `compare_products` | 성분표 두 개의 겹치는 성분·한쪽에만 있는 성분·규정에 걸린 성분 | `text_a`, `text_b`, `question`, `allergies`, `pregnant_or_nursing` |
| `check_recall` | 제품 이름으로 식약처 회수·판매중지 이력의 후보 찾기 | `product_name`, `question` |

`check_recall`은 **공개 기간 안의 이력만** 담습니다. 이력이 없다는 것은 안전하다는 뜻이 아닙니다. 회수 데이터
(`data/processed/recalls.sqlite`, `docs/DATA_SOURCES.md`)가 없으면 "조회할 수 없습니다"라고 답합니다.
질문의 의도를 고르는 일은 Claude가 하므로 라우터는 MCP에 넣지 않았습니다.

리소스 `ingredient://{ingredient_id}`: 성분 상세(이름, CAS, 별칭, 해당 규정).

알레르기 결과의 상태는 네 가지입니다: `found`(있음), `uncertain`(비슷한 이름이 있으니 확인 필요),
`unrecognized`(그 이름을 성분으로 확인하지 못함), `none`(확인된 성분이 성분표에 없음).

## 준비

[README의 실행 방법](../README.md#실행-방법)을 따라 `uv sync`와 데이터 준비(DB, 지식 색인)를 마친 상태여야 합니다.
서버만 따로 확인하려면 저장소 폴더에서 다음을 실행합니다. 오류 없이 대기하면 정상이고 `Ctrl+C`로
끝냅니다.

```powershell
uv run python -m flipfact.mcp_server.server
```

## Claude Desktop에 연결

1. Claude Desktop의 메뉴 → **Settings → Developer → Edit Config**를 누릅니다.
   Windows의 설정 파일은 공식 문서상 `%APPDATA%\Claude\claude_desktop_config.json`입니다. Microsoft Store
   형태(버전 19.56994.1.0, 2026-12-24 확인)에서는
   `%LOCALAPPDATA%\Claude-Data\claude_pzs8sxrjxfjjc\claude_desktop_config.json`이었습니다. 개발자 메뉴가
   보이지 않으면 이 파일을 직접 고칩니다. 고치기 전에 복사본을 만들고, 다른 설정은 지우지 마세요.
2. 아래 내용을 넣습니다. 경로 두 개는 내 컴퓨터에 맞게 바꾸고, `\`는 `\\`로 두 번 씁니다.
   `uv.exe`의 전체 경로는 PowerShell에서 `(Get-Command uv).Source`로 확인합니다.

```json
{
  "mcpServers": {
    "flipfact": {
      "command": "C:\\Users\\<사용자>\\.local\\bin\\uv.exe",
      "args": [
        "run", "--directory", "C:\\path\\to\\flipfact",
        "python", "-m", "flipfact.mcp_server.server"
      ]
    }
  }
}
```

3. Claude Desktop을 **완전히 종료**(작업 표시줄 아이콘에서 Quit)한 뒤 다시 켭니다.
4. 대화창의 도구(커넥터) 목록에 `flipfact`가 보이면 "이 성분표 규정 검사해줘: 정제수, …"처럼 묻습니다.

`--directory`가 필요한 이유: 데이터 경로가 저장소 폴더 기준의 상대 경로입니다.

### 처음 호출이 느릴 때

서버는 뜨자마자 뒤에서 모델과 데이터를 불러옵니다. 개발 PC에서 재 보니 **앱을 켠 직후에 바로 부르면
11~36초**, 45초 뒤에 부르면 0.2초였습니다. 시간 초과가 나면 잠시 뒤 다시 요청하세요. Claude Desktop의
제한 시간은 확인하지 못했습니다.

### 미리 불러오기 끄기 (메모리 줄이기)

기본은 켜짐입니다. 설정 파일의 서버 항목에 `env`를 넣으면 끌 수 있습니다.

```json
"flipfact": {
  "command": "…",
  "args": ["…"],
  "env": { "FLIPFACT_MCP_PRELOAD": "off" }
}
```

끄면 호출을 받지 않는 서버는 모델을 불러오지 않습니다(개발 PC에서 작업 집합 115MB, 불러온 서버는
약 1.4GB). 대신 **첫 도구 호출이 모델을 불러오는 동안 기다려 38초까지 걸릴 수 있고**, Claude Desktop의
제한 시간을 확인하지 못해 시간 초과가 날 수 있습니다. 바꾼 뒤에는 앱을 Quit하고 다시 켭니다.

### 문제가 생기면

- 로그: `%APPDATA%\Claude\logs`의 `mcp.log`와 `mcp-server-flipfact.log`
- 위 "준비"의 명령을 직접 실행해 오류 메시지를 확인합니다.
- 도구가 호출되면 `mcp-server-flipfact.log`에 `도구 check_regulations pid=… 0.21초 ok`처럼 한 줄이
  남습니다(입력 내용은 남기지 않습니다).

### 서버가 두 개 뜨는 것

확인한 버전의 Claude Desktop은 서버를 **두 개** 띄웠습니다(앱 안의 서로 다른 두 부분이 각각 연결). 둘 다
모델을 미리 불러오면 메모리를 약 1.7GB 씁니다. 앱을 Quit하면 둘 다 종료됩니다. 둘 중 한 곳의 호출은
`mcp.log`에 남지 않으므로, 호출 여부는 위의 `mcp-server-flipfact.log` 줄로 확인합니다.

## 개인정보

- FlipFact 서버는 받은 성분표·질문·알레르기를 파일이나 로그에 저장하지 않습니다.
- 모델을 불러올 때 Hugging Face Hub에 확인 요청을 보냅니다(성분표는 보내지 않습니다).
- Claude Desktop에 입력한 내용과 도구 결과는 **Claude(Anthropic)에 전달**되며, 그 처리와 사용량은 내
  Claude 계정의 설정과 요금제를 따릅니다.
