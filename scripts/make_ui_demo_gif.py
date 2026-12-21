"""M2 데모 GIF를 만든다: 브라우저에서 찍어 둔 화면 캡처 8장을 설명 줄과 함께 묶는다.

실행: uv run python scripts/make_ui_demo_gif.py [캡처_폴더]
결과: docs/assets/07_ui_demo.gif (README 맨 위용, 15~20초, 5MB 이하)

캡처는 키 없는 환경(유료 호출 0건)에서 로컬 API + Streamlit(HTTP 모드)을 띄워 찍었다.
- 장면 1~2(예시 보기)의 AI 설명은 미리 만들어 둔 예시 리포트다. 화면에도 그렇게 적는다.
- 장면 3(직접 분석)은 AI 없이 코드가 공식 자료로 만든 판정이다. 화면에도 그렇게 적는다.
성분표는 모두 이 저장소에서 직접 만든 가상 목록이다(브랜드 제품의 원문이 아니다).
"""

import sys
from pathlib import Path

from PIL import Image, ImageFont

from flipfact.config import DEMO_GIF_CAPTION_FONT_SIZE, DEMO_LABEL
from flipfact.demo.ui_gif import Scene, build_frames, save_ui_gif, total_ms, validate_gif

FONT_PATH = Path("C:/Windows/Fonts/malgun.ttf")
DEFAULT_SHOTS_DIR = Path(".playwright-mcp/gif")
GIF_PATH = Path("docs/assets/07_ui_demo.gif")

# (캡처 파일, 설명, 보여 주는 시간 ms). 페이드 7장(약 0.5초)을 더해 전체 약 17.7초.
SCENES = [
    ("f01_label.png", f"① 예시 보기 ({DEMO_LABEL}) — 형광펜 성분을 누르면", 2200),
    ("f02_flipped.png", "카드가 뒤집혀 별표 번호·한도·출처가 보입니다", 2200),
    ("f03_ai_closed.png", "② 같은 예시의 AI 설명 (미리 만들어 둔 예시 리포트)", 1200),
    ("f04_ai_open.png", "문장마다 근거 각주가 붙어 있고", 2200),
    ("f05_popover.png", "각주를 누르면 근거 원문과 고시 출처가 열립니다", 3200),
    ("f06_input.png", f"③ 직접 분석 ({DEMO_LABEL}) — 입력하고 분석하면", 1800),
    ("f07_progress.png", "진행 단계가 보이고", 1800),
    ("f08_result.png", "판정 카드가 나옵니다 (이 환경은 AI 설명 없이 규정 판정만)", 2600),
]


def main() -> None:
    shots_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_SHOTS_DIR
    font = ImageFont.truetype(str(FONT_PATH), DEMO_GIF_CAPTION_FONT_SIZE)
    scenes = []
    for name, caption, hold_ms in SCENES:
        with Image.open(shots_dir / name) as shot:
            scenes.append(Scene(shot.convert("RGB"), caption, hold_ms))
    frames = build_frames(scenes, font)
    GIF_PATH.parent.mkdir(parents=True, exist_ok=True)
    save_ui_gif(frames, str(GIF_PATH))
    seconds = validate_gif(GIF_PATH)  # 범위를 벗어나면 여기서 에러
    size = GIF_PATH.stat().st_size
    print(f"{GIF_PATH}: 프레임 {len(frames)}개, {seconds:.1f}초, {size / 1024:.0f}KB")
    assert round(seconds * 1000) == total_ms(frames)


if __name__ == "__main__":
    main()
