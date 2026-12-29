"""공개 전 점검(비밀 값, 브랜드 원문) 테스트.

점검 코드가 조용히 실패하면 "0건"이 안전의 증거가 되지 못한다. 그래서 실제로 심은 값이 잡히는지
(양성 대조)와, 점검할 수 없을 때 통과가 아니라 실패하는지(fail closed)를 확인한다.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest
import yaml

from flipfact.release.public_check import (
    KNOWN_FAKE_SECRETS,
    SECRET_PATTERNS,
    PublicCheckError,
    brand_fingerprints,
    commit_identity_domains,
    scan_brand_text,
    scan_secrets,
)

FAKE_ANTHROPIC = "sk-ant-api03-" + "A" * 40
FAKE_SERVICE_KEY = "ab12" * 16  # 64자 16진수. data.go.kr 인증키와 같은 모양


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.email=t@t.t", "-c", "user.name=t", *args],
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    return tmp_path


def _commit(repo: Path, message: str) -> None:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)


# ---------- 비밀 값 ----------


def test_secret_in_a_deleted_file_is_still_found_in_history(repo: Path) -> None:
    (repo / "leak.txt").write_text(f"ANTHROPIC_API_KEY={FAKE_ANTHROPIC}\n", encoding="utf-8")
    _commit(repo, "add")
    (repo / "leak.txt").unlink()
    _commit(repo, "remove")

    hits = scan_secrets(repo)

    assert {h.pattern for h in hits} >= {"anthropic"}
    assert all(h.path == "leak.txt" for h in hits)


def test_service_key_assignment_is_found(repo: Path) -> None:
    (repo / "notes.md").write_text(f'DATA_GO_KR_SERVICE_KEY="{FAKE_SERVICE_KEY}"\n', "utf-8")
    _commit(repo, "add")

    assert any(h.pattern == "key_assignment" for h in scan_secrets(repo))


def test_hits_never_contain_the_secret_value(repo: Path) -> None:
    (repo / "leak.txt").write_text(f"k={FAKE_ANTHROPIC}\n", encoding="utf-8")
    _commit(repo, "add")

    hits = scan_secrets(repo)

    assert hits
    assert FAKE_ANTHROPIC not in repr(hits)
    assert "AAAAAAAA" not in repr(hits)


def test_sha256_hashes_and_empty_env_example_are_not_secrets(repo: Path) -> None:
    (repo / "manifest.csv").write_text(f"path,sha256\nx.bin,{FAKE_SERVICE_KEY}\n", "utf-8")
    (repo / ".env.example").write_text("ANTHROPIC_API_KEY=\nDATA_GO_KR_SERVICE_KEY=\n", "utf-8")
    _commit(repo, "add")

    assert scan_secrets(repo) == []


def test_secret_on_another_branch_is_found(repo: Path) -> None:
    (repo / "a.txt").write_text("ok\n", encoding="utf-8")
    _commit(repo, "base")
    _git(repo, "checkout", "-q", "-b", "side")
    (repo / "b.txt").write_text(f"k={FAKE_ANTHROPIC}\n", encoding="utf-8")
    _commit(repo, "side")
    _git(repo, "checkout", "-q", "-")

    assert any(h.path == "b.txt" for h in scan_secrets(repo))


# ---------- 알려진 가짜 값 예외 (경로와 값이 모두 같을 때만) ----------


@pytest.fixture(params=sorted(KNOWN_FAKE_SECRETS), ids=lambda pair: pair[0])
def known_fake(request: pytest.FixtureRequest) -> tuple[str, str]:
    return request.param


def test_only_the_recorded_pairs_are_exempt() -> None:
    """예외를 늘리려면 이 목록도 같이 고치고 `public_check`에 이유를 적는다."""
    assert sorted(path for path, _ in KNOWN_FAKE_SECRETS) == [
        "tests/test_bundle_download.py",
        "tests/test_llm_outage.py",
    ]


def _write(repo: Path, path: str, text: str) -> None:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def test_the_known_fake_token_in_its_own_test_file_is_not_reported(
    repo: Path, known_fake: tuple[str, str]
) -> None:
    path, value = known_fake
    _write(repo, path, f'{value}"\n')
    _commit(repo, "fake token in a test")

    assert scan_secrets(repo) == []


def test_the_same_value_in_another_file_is_still_reported(
    repo: Path, known_fake: tuple[str, str]
) -> None:
    _, value = known_fake
    _write(repo, "src/settings.py", f'{value}"\n')
    _commit(repo, "same text, other file")

    assert [h.path for h in scan_secrets(repo)] == ["src/settings.py"]


def test_another_value_in_the_exempt_file_is_still_reported(
    repo: Path, known_fake: tuple[str, str]
) -> None:
    path, _ = known_fake
    _write(repo, path, f'TOKEN = "{FAKE_ANTHROPIC}"\n')
    _commit(repo, "real-looking token in the test file")

    assert {h.path for h in scan_secrets(repo)} == {path}


def test_a_real_looking_secret_next_to_the_known_fake_is_still_reported(
    repo: Path, known_fake: tuple[str, str]
) -> None:
    path, value = known_fake
    _write(repo, path, f'{value}"\nANTHROPIC_API_KEY={FAKE_ANTHROPIC}\n')
    _commit(repo, "fake and real-looking on one file")

    hits = scan_secrets(repo)

    assert hits and all(h.path == path for h in hits)
    assert "anthropic" in {h.pattern for h in hits}


def test_a_longer_value_that_only_starts_like_the_known_fake_is_reported(
    repo: Path, known_fake: tuple[str, str]
) -> None:
    path, value = known_fake
    _write(repo, path, f'{value}_EXTRA_CHARACTERS"\n')
    _commit(repo, "longer value")

    assert {h.path for h in scan_secrets(repo)} == {path}


# ---------- 브랜드 원문 ----------

BRAND_RAW = """\
# 제품 전성분 원문
### ko-001 | 세럼 | 이니스프리 | 20261215 | ko | 가상 제품 | abc
정제수, 글리세린, 부틸렌글라이콜, 1,2-헥산다이올, 나이아신아마이드, 판테놀, 알란토인, 베타인
### ko-002 | 크림 | 미쟝센 | 20261215 | ko | 가상 제품 2 | def
카프릴릭/카프릭트라이글리세라이드, 세틸알코올, 스테아릭애씨드, 토코페롤, 잔탄검, 향료
"""
RUN = ["정제수", "글리세린", "부틸렌글라이콜", "1,2-헥산다이올", "나이아신아마이드", "판테놀"]


@pytest.fixture
def raw_file(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("raw") / "ingredients_raw.txt"
    path.write_text(BRAND_RAW, encoding="utf-8")
    return path


def test_fingerprints_cover_runs_of_k_tokens(raw_file: Path) -> None:
    prints = brand_fingerprints(raw_file, k=6)

    assert prints  # 첫 제품은 성분이 8개라 6개 묶음이 3개 나온다
    assert set(prints.values()) <= {"ko-001", "ko-002"}


def test_missing_raw_file_fails_closed(tmp_path: Path, repo: Path) -> None:
    with pytest.raises(PublicCheckError):
        scan_brand_text(repo, tmp_path / "없는파일.txt")


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("쉼표로 나열", ", ".join(RUN)),
        ("JSON 배열", json.dumps(RUN, ensure_ascii=False)),
        ("한 줄에 하나씩", "\n".join(RUN)),
        ("마크다운 표", "| " + " · ".join(RUN) + " |"),
    ],
)
def test_brand_run_is_found_whatever_the_delimiter(
    repo: Path, raw_file: Path, name: str, content: str
) -> None:
    (repo / "doc.md").write_text(content, encoding="utf-8")
    _commit(repo, "add")

    hits = scan_brand_text(repo, raw_file)

    assert {h.path for h in hits} == {"doc.md"}, name
    assert hits[0].product_ids == ["ko-001"]


def test_brand_run_deleted_from_head_is_still_found_in_history(repo: Path, raw_file: Path) -> None:
    (repo / "doc.md").write_text(", ".join(RUN), encoding="utf-8")
    _commit(repo, "add")
    (repo / "doc.md").write_text("지웠다\n", encoding="utf-8")
    _commit(repo, "remove")

    assert scan_brand_text(repo, raw_file, history=False) == []
    assert [h.path for h in scan_brand_text(repo, raw_file, history=True)] == ["doc.md"]


def test_short_overlap_and_unrelated_text_are_not_flagged(repo: Path, raw_file: Path) -> None:
    (repo / "a.md").write_text(", ".join(RUN[:5]), encoding="utf-8")  # k=6보다 짧다
    (repo / "b.md").write_text("정제수와 글리세린은 어느 제품에나 들어간다.\n", encoding="utf-8")
    _commit(repo, "add")

    assert scan_brand_text(repo, raw_file) == []


def test_the_raw_file_itself_is_not_reported_if_it_is_tracked(repo: Path) -> None:
    raw = repo / "data" / "raw" / "products" / "ingredients_raw.txt"
    raw.parent.mkdir(parents=True)
    raw.write_text(BRAND_RAW, encoding="utf-8")
    _commit(repo, "tracked by mistake")

    hits = scan_brand_text(repo, raw)

    # 원문 파일이 추적되고 있다면 그 자체가 가장 큰 문제이므로 반드시 보고해야 한다.
    assert [h.path for h in hits] == ["data/raw/products/ingredients_raw.txt"]


# ---------- 커밋 작성자 ----------


def test_commit_identities_report_domains_and_counts_only(repo: Path) -> None:
    for i, email in enumerate(["me@example.org", "me@example.org", "you@other.dev"]):
        (repo / f"f{i}.txt").write_text(str(i), encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "-c", f"user.email={email}", "commit", "-q", "-m", f"c{i}")

    result = commit_identity_domains(repo)

    assert result == {"example.org": 2, "other.dev": 1}
    assert "me@" not in repr(result)


def test_the_check_runs_before_every_push() -> None:
    text = (Path(__file__).resolve().parents[1] / ".pre-commit-config.yaml").read_text("utf-8")
    hooks = {h["id"]: h for repo in yaml.safe_load(text)["repos"] for h in repo["hooks"]}
    hook = hooks["public-release-check"]
    assert hook["stages"] == ["pre-push"] and hook["always_run"] is True
    assert "scripts/check_public_release.py" in hook["entry"]


def test_the_langsmith_key_shape_is_a_secret() -> None:
    fake = "lsv2_" + "pt_" + "0123456789abcdef" * 2 + "_0123456789"

    assert re.search(SECRET_PATTERNS["langsmith_key"], f"x = {fake}")
    assert not re.search(SECRET_PATTERNS["langsmith_key"], "lsv2_pt_짧음")
