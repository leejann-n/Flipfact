"""규칙·통념 파일에서 아직 검수하지 않은 줄을 보여 준다. 보고용이며 파일을 로딩하지 않는다."""

from flipfact import config
from flipfact.personalize.rules_loader import unreviewed_lines


def main() -> None:
    total = 0
    for path in (config.ROUTINE_RULES_PATH, config.MYTH_CHECKS_PATH):
        for number, line in unreviewed_lines(path):
            total += 1
            print(f"{path}:{number}: {line}")
    print(f"미검수 {total}줄")


if __name__ == "__main__":
    main()
