"""M1 데모 GIF를 만든다: `cli_analyze.py`를 실제로 실행하고 그 출력을 터미널 애니메이션으로 옮긴다.

실행: uv run python scripts/make_cli_demo_gif.py
결과: docs/assets/03_cli_demo.gif, docs/assets/03_cli_demo_outputs.txt(GIF에 쓴 실제 출력 기록)
예시 성분표는 이 파일에서 직접 만든 것이다(브랜드 제품의 원문이 아니다).
출력은 실행 결과 그대로이고 꾸미지 않는다. 화면 너비에 맞춘 줄바꿈만 한다.
"""

import os
import subprocess
import sys
from pathlib import Path

from PIL import ImageFont

from flipfact.demo.terminal_gif import DemoStyle, render_example, save_gif

FONT_PATH = Path("C:/Windows/Fonts/malgun.ttf")
GIF_PATH = Path("docs/assets/03_cli_demo.gif")
OUTPUTS_PATH = Path("docs/assets/03_cli_demo_outputs.txt")
MAX_BYTES = 5 * 1024 * 1024

# 직접 만든 예시다. 금지·제한·조건부·범위 밖·근거 없음이 고루 나오도록 골랐다.
EXAMPLES = [
    "정제수, 글리세린, 1,2-헥산다이올, 페녹시에탄올, 토코페롤, 향료",
    "정제수, p-페닐렌디아민, 하이드로젠퍼옥사이드, 황색4호",
    "정제수, 메탄올, 하이드로퀴논, d-리모넨, 사프롤, 티타늄디옥사이드 (CI 77891)",
]


def run_cli(text: str) -> str:
    """실제 CLI를 실행해 표준출력을 그대로 받는다(경고가 나가는 표준에러는 화면에 쓰지 않는다)."""
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    done = subprocess.run(
        [sys.executable, "-X", "utf8", "scripts/cli_analyze.py", text],
        capture_output=True,
        env=env,
        check=True,
    )
    return done.stdout.decode("utf-8").replace("\r\n", "\n").rstrip("\n")


def main() -> None:
    font = ImageFont.truetype(str(FONT_PATH), 15)
    style = DemoStyle()
    frames = []
    records = []
    for text in EXAMPLES:
        output = run_cli(text)
        records.append(f'$ uv run python scripts/cli_analyze.py "{text}"\n{output}\n')
        command = f'uv run python scripts/cli_analyze.py "{text}"'
        frames += render_example(command, output, font, style)
    GIF_PATH.parent.mkdir(parents=True, exist_ok=True)
    save_gif(frames, str(GIF_PATH))
    OUTPUTS_PATH.write_text("\n".join(records), encoding="utf-8", newline="\n")
    size = GIF_PATH.stat().st_size
    print(f"{GIF_PATH}: 프레임 {len(frames)}개, {size / 1024:.0f}KB")
    if size > MAX_BYTES:
        raise SystemExit("GIF가 5MB를 넘는다. 프레임 수나 크기를 줄여야 한다.")


if __name__ == "__main__":
    main()
