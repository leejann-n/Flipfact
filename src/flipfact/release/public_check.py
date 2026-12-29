"""저장소를 공개하기 전에 하는 점검: 비밀 값과 브랜드 원문.

공통 원칙
- **전체 이력**을 본다. 지금 파일에서 지웠어도 이력에 남아 있으면 공개 저장소에서 보인다.
- **값은 출력하지 않는다.** 위치와 앞 4글자·길이만 남긴다(점검 결과가 새로운 유출이 되지 않게).
- **점검할 수 없으면 통과가 아니라 실패한다.** 원문 파일이 없거나 패턴이 잘못되면 예외를 낸다.
  "0건"이 안전의 증거가 되려면 점검 코드가 조용히 실패하지 않아야 한다(양성 대조는 테스트에 있다).

한계
- 64자 16진수 같은 "모양만 있는" 값은 잡지 않는다. 이 저장소에서 그런 값은 전부 sha256 해시였고
  인증키와 구분할 수 없어서다. 인증키는 `이름=값` 대입 패턴으로 잡는다.
  이름 없이 붙여 넣은 키는 못 잡는다.
- 브랜드 원문은 성분 k개(기본 6)가 이어지는 구간이 겹치는지만 본다.
  짧은 인용이나 말바꿈은 못 잡는다.
- GitHub 쪽에만 남은 객체(PR 참조, 삭제된 브랜치의 캐시)는 로컬 .git에서 볼 수 없다.
"""

from __future__ import annotations

import re
import subprocess
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from flipfact import config

SECRET_PATTERNS: dict[str, str] = {
    "anthropic": r"sk-ant-[A-Za-z0-9_\-]{20,}",
    "openai": r"sk-(?:proj-)?[A-Za-z0-9_\-]{32,}",
    "aws_access_key": r"AKIA[0-9A-Z]{16}",
    "github_token": r"gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}",
    "google_api_key": r"AIza[0-9A-Za-z_\-]{35}",
    "hf_token": r"hf_[A-Za-z0-9]{30,}",
    "private_key_block": r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----",
    "slack_token": r"xox[baprs]-[A-Za-z0-9-]{10,}",
    "langfuse_key": r"(?:sk|pk)-lf-[A-Za-z0-9\-]{20,}",
    "langsmith_key": r"lsv2_(?:pt|sk)_[A-Za-z0-9_]{32,}",
    "key_assignment": (
        r"(?i)(?:api[_-]?key|secret|token|passwd|password|service[_-]?key)"
        r"\s*[:=]\s*['\"]?[A-Za-z0-9%/+=_\-]{20,}"
    ),
}


# 알려진 가짜 값 예외: (파일 경로, 패턴이 잡은 전체 문자열) 한 쌍.
# 이유: 번들 다운로더 테스트(c3cb975)가 "토큰이 오류 메시지에 노출되지 않는다"를 확인하려고
# 넣은 가짜 토큰이 `이름=값` 패턴에 걸린다. 실제 키가 아니다. 이 값은 이미 이력에 있고,
# 이력을 다시 쓰면 뒤의 커밋 SHA 31개가 바뀌어 매니페스트·평가 기록의 SHA 인용이
# 어긋나므로 이력은 그대로 둔다(사용자 결정, 2026-12-22).
# 경로와 값이 **둘 다** 같을 때만 건너뛴다.
# 다른 파일의 같은 값, 같은 파일의 다른 값, 더 긴 값은 그대로 보고한다.
# 늘리려면 이유를 적고 테스트(`test_public_release_check.py`)의 "한 쌍뿐" 단언도 함께 본다.
# 두 번째 쌍(b25b538): API 오류 안내 테스트가 "키가 화면·응답에 새지 않는다"를 확인하려고 넣은
# 가짜 키가 `anthropic` 패턴에 걸린다. 실제 키가 아니다(`.env`의 값과 다른 것을 확인, 2026-12-23).
# 이미 공개 이력에 있어 같은 방식으로 처리하고, 파일의 값은 패턴에 걸리지 않게 바꿨다.
# 값 전체를 한 줄에 쓰면 점검기가 이 파일을 비밀 값으로 읽으므로 나눠서 적는다.
KNOWN_FAKE_SECRETS: frozenset[tuple[str, str]] = frozenset(
    {
        ("tests/test_bundle_download.py", 'SECRET = "' + "ghp_" + "SECRET_TOKEN_VALUE_123"),
        ("tests/test_llm_outage.py", "sk-ant-" + "api03-SECRETSECRETSECRET"),
    }
)


class PublicCheckError(RuntimeError):
    """점검 자체를 할 수 없을 때. 통과로 취급하면 안 된다."""


@dataclass(frozen=True)
class SecretHit:
    pattern: str
    path: str
    masked: str  # 값의 앞 4글자와 길이만. 값 전체는 담지 않는다.


@dataclass(frozen=True)
class BrandHit:
    path: str
    product_ids: list[str]


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _all_revisions(repo: Path) -> list[str]:
    proc = _git(repo, "rev-list", "--all")
    if proc.returncode != 0:
        raise PublicCheckError(f"git rev-list 실패: {proc.stderr[:200]}")
    return proc.stdout.split()


def scan_secrets(repo: Path) -> list[SecretHit]:
    """모든 브랜치·이력에서 비밀 값 패턴을 찾는다. 같은 (패턴, 파일, 값)은 한 번만 보고한다."""
    revisions = _all_revisions(repo)
    found: dict[tuple[str, str, str], SecretHit] = {}
    for name, pattern in SECRET_PATTERNS.items():
        # 윈도우 명령줄 길이 제한 때문에 리비전을 나눠서 넘긴다.
        for start in range(0, len(revisions), config.RELEASE_CHECK_REVISION_CHUNK):
            chunk = revisions[start : start + config.RELEASE_CHECK_REVISION_CHUNK]
            proc = _git(repo, "grep", "-I", "-n", "-P", "-e", pattern, *chunk)
            if proc.returncode not in (0, 1):  # 1은 "일치 없음"
                raise PublicCheckError(f"패턴 '{name}' 검색 실패: {proc.stderr[:200]}")
            for line in proc.stdout.splitlines():
                _rev, _, rest = line.partition(":")
                path, _, rest = rest.partition(":")
                _lineno, _, text = rest.partition(":")
                match = re.search(pattern, text)
                value = match.group(0) if match else ""
                if (path, value) in KNOWN_FAKE_SECRETS:
                    continue
                masked = f"{value[:4]}…({len(value)}자)"
                found.setdefault((name, path, masked), SecretHit(name, path, masked))
    return sorted(found.values(), key=lambda h: (h.pattern, h.path, h.masked))


# 성분 사이의 쉼표만 구분자로 본다. "1,2-헥산다이올"처럼 숫자 사이의 쉼표는 이름의 일부다.
_NAME_SPLIT = re.compile(r"(?<!\d),|,(?!\d)|[，、]")


def _squash(text: str) -> str:
    """구분자(쉼표, 따옴표, 줄바꿈, 표 기호)와 무관하게 비교하려고 글자·숫자만 남긴다."""
    return re.sub(r"[^0-9A-Za-z가-힣]", "", text)


def brand_fingerprints(
    raw_file: Path, *, k: int = config.RELEASE_CHECK_BRAND_RUN_LENGTH
) -> dict[str, str]:
    """원문 파일의 `### id | ...` 섹션마다 성분 k개 이어붙임 → 제품 id."""
    if not raw_file.is_file():
        raise PublicCheckError(f"브랜드 원문 파일이 없어 점검할 수 없다: {raw_file}")
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in raw_file.read_text(encoding="utf-8").splitlines():
        if line.startswith("###"):
            current = line[3:].split("|")[0].strip()
            sections[current] = []
        elif current is not None and not line.startswith("#"):
            sections[current].append(line)
    prints: dict[str, str] = {}
    for product_id, lines in sections.items():
        tokens = [_squash(t) for t in _NAME_SPLIT.split(" ".join(lines))]
        tokens = [
            t for t in tokens if t
        ]  # 짧은 토큰도 남긴다: "1,2-헥산다이올"은 "1"과 "2-헥산다이올"로 쪼개진다
        for i in range(len(tokens) - k + 1):
            prints.setdefault("".join(tokens[i : i + k]), product_id)
    if not prints:
        raise PublicCheckError(f"원문 파일에서 지문을 하나도 만들지 못했다: {raw_file}")
    return prints


def _blobs(repo: Path, *, history: bool) -> dict[str, str]:
    """blob sha → 경로. history면 모든 리비전의 모든 파일, 아니면 HEAD 파일만."""
    if history:
        proc = _git(repo, "rev-list", "--objects", "--all")
        pairs = (line.partition(" ") for line in proc.stdout.splitlines())
        blobs = {sha: path for sha, _, path in pairs if path}
    else:
        proc = _git(repo, "ls-tree", "-r", "HEAD")
        blobs = {}
        for line in proc.stdout.splitlines():
            meta, _, path = line.partition("\t")
            blobs[meta.split()[2]] = path
    if proc.returncode != 0:
        raise PublicCheckError(f"git 객체 목록 실패: {proc.stderr[:200]}")
    return blobs


def scan_brand_text(
    repo: Path,
    raw_file: Path,
    *,
    history: bool = True,
    k: int = config.RELEASE_CHECK_BRAND_RUN_LENGTH,
) -> list[BrandHit]:
    """커밋된 파일(이력 포함)에 브랜드 원문과 겹치는 성분 k개 구간이 있는지 본다."""
    prints = brand_fingerprints(raw_file, k=k)
    blobs = _blobs(repo, history=history)
    proc = subprocess.Popen(
        ["git", "-C", str(repo), "cat-file", "--batch"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    assert proc.stdin is not None and proc.stdout is not None
    hits: dict[str, set[str]] = defaultdict(set)
    try:
        for sha, path in blobs.items():
            proc.stdin.write(f"{sha}\n".encode())
            proc.stdin.flush()
            header = proc.stdout.readline().split()
            if len(header) < 3:
                continue
            kind, size = header[1], int(header[2])
            body = proc.stdout.read(size)
            proc.stdout.read(1)
            if (
                kind != b"blob"
                or size > config.RELEASE_CHECK_MAX_BLOB_BYTES
                or b"\x00" in body[:2000]
            ):
                continue
            squashed = _squash(body.decode("utf-8", "replace"))
            hits[path].update(pid for fp, pid in prints.items() if fp in squashed)
    finally:
        proc.stdin.close()
        proc.wait()
    return [BrandHit(path, sorted(ids)) for path, ids in sorted(hits.items()) if ids]


def commit_identity_domains(repo: Path) -> dict[str, int]:
    """모든 커밋의 작성자·커미터 이메일 도메인별 커밋 수 (공개하면 주소가 이력에 보인다).

    주소 자체는 담지 않는다(점검 결과가 새로운 노출이 되지 않게).
    """
    proc = _git(repo, "log", "--all", "--format=%ae%n%ce")
    if proc.returncode != 0:
        raise PublicCheckError(f"git log 실패: {proc.stderr[:200]}")
    emails_per_commit = [e for e in proc.stdout.splitlines() if e]
    counts: dict[str, int] = defaultdict(int)
    # 한 커밋에서 작성자와 커미터가 같으면 한 번만 센다.
    for author, committer in zip(emails_per_commit[0::2], emails_per_commit[1::2], strict=True):
        for email in {author, committer}:
            counts[email.rpartition("@")[2] or "(이메일 없음)"] += 1
    return dict(counts)
