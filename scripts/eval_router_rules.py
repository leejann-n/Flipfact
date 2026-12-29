"""규칙 라우터(C)를 dev에서 채점한다. 비용이 없다. test 실행은 세 안을 함께 도는 U10에서 한다."""

from flipfact import config
from flipfact.eval.router_cases import load_cases
from flipfact.eval.router_score import score
from flipfact.router.models import RouteContext
from flipfact.router.rules import route_by_rules


def main() -> None:
    cases = load_cases(config.ROUTER_DEV_PATH)
    result = score(cases, [route_by_rules(c.text, RouteContext()).intent for c in cases])
    print(f"dev 정확도 {result.correct}/{result.total} = {result.accuracy:.1%}")
    for intent, row in result.confusion.items():
        print(f"  {intent}: {row}")


if __name__ == "__main__":
    main()
