"""DB와 수작업 표에서 RuleChecker를 한 번에 만든다. 평가 러너와 CLI가 같은 조립을 쓰게 한다."""

from pathlib import Path

from flipfact.config import DB_PATH, FAMILIES_PATH
from flipfact.regulation.checker import RuleChecker, UncertainPolicy
from flipfact.regulation.families import load_families
from flipfact.regulation.index import (
    load_master_cas,
    load_master_names,
    load_master_synonyms,
    load_rules,
)
from flipfact.regulation.salts import load_salt_words


def build_checker(
    db_path: Path = DB_PATH,
    *,
    families_path: Path = FAMILIES_PATH,
    uncertain_matches: UncertainPolicy = "ignore",
) -> RuleChecker:
    rules = load_rules(db_path)
    return RuleChecker(
        rules,
        families=load_families(families_path, rules=rules),
        salt_words=load_salt_words(db_path),
        master_cas=load_master_cas(db_path),
        master_names=load_master_names(db_path),
        master_synonyms=load_master_synonyms(db_path),
        uncertain_matches=uncertain_matches,
    )
