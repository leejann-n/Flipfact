"""라우터가 주고받는 값. 라우터는 "어디로 보낼지"만 정하고 판정과 근거는 정하지 않는다."""

from collections.abc import Callable

from pydantic import BaseModel

from flipfact.router.intents import Intent


class RouteContext(BaseModel):
    """직전 대화에서 라우터가 볼 수 있는 것: 성분 표기뿐이다."""

    ingredients: list[str] = []  # 직전 분석의 성분
    flagged: list[str] = []  # 그중 규정에 걸린 성분
    focus: list[str] = []  # 방금 답한 성분


class Route(BaseModel):
    intent: Intent
    product_name: str = ""  # recall: 조회할 품목명
    ingredients: list[str] = []  # qa: 질문이 가리키는 성분. 코드가 다시 대조한다


Router = Callable[[str, RouteContext], Route]
