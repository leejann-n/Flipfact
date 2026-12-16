"""지식 문서를 검색 단위(chunk)로 자른다. (Phase 03 K6)

청킹 전략을 둘 둔다. K8에서 dev 평가셋으로 비교한다(둘 다 같은 claim을 쓰므로 근거는 같다).
- `section`(기본): 성분의 섹션 하나 = chunk 하나. 문맥(같은 성분·같은 섹션의 claim들)이 함께 간다.
- `claim`: claim 하나 = chunk 하나. 더 잘게 나뉘어 정확하지만 문맥이 줄어든다.
chunk 본문 맨 앞에 성분명과 섹션 이름을 붙인다. 검색이 어느 성분의 무슨 얘기인지 알게 한다.
메타데이터에는 근거를 따라가는 데 필요한 것(성분 id, 섹션, claim id 목록, 출처 URL)을 넣는다.
"""

from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel

from flipfact.config import KNOWLEDGE_SECTIONS
from flipfact.rag.knowledge import KnowledgeClaim, KnowledgeDoc

Strategy = Literal["section", "claim"]
SEPARATOR = "|"


class Chunk(BaseModel):
    chunk_id: str
    text: str
    ingredient_id: str
    section: str
    claim_ids: str  # `|`로 연결
    source_urls: str  # `|`로 연결(중복 제거, 순서 유지)

    def metadata(self) -> dict[str, str]:
        return {
            "ingredient_id": self.ingredient_id,
            "section": self.section,
            "claim_ids": self.claim_ids,
            "source_urls": self.source_urls,
        }


def _chunk(
    doc: KnowledgeDoc, section: str, claims: Sequence[KnowledgeClaim], chunk_id: str
) -> Chunk:
    header = f"{doc.name_ko} — {KNOWLEDGE_SECTIONS[section]}"
    urls = list(dict.fromkeys(c.claim.source_url for c in claims))
    return Chunk(
        chunk_id=chunk_id,
        text=header + "\n" + "\n".join(c.claim.text for c in claims),
        ingredient_id=doc.ingredient_id,
        section=section,
        claim_ids=SEPARATOR.join(c.claim_id for c in claims),
        source_urls=SEPARATOR.join(urls),
    )


def chunk_docs(docs: Sequence[KnowledgeDoc], strategy: Strategy = "section") -> list[Chunk]:
    """문서를 chunk로 자른다. 비어 있는 섹션은 chunk를 만들지 않는다(없는 근거를 만들지 않는다)."""
    chunks: list[Chunk] = []
    for doc in sorted(docs, key=lambda d: d.ingredient_id):
        for section in KNOWLEDGE_SECTIONS:
            claims = doc.section_claims(section)
            if not claims:
                continue
            if strategy == "section":
                chunks.append(_chunk(doc, section, claims, f"{doc.ingredient_id}/{section}"))
            else:
                chunks += [_chunk(doc, section, [c], c.claim_id) for c in claims]
    return chunks
