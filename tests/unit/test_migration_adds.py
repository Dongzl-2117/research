"""scripts/migration_adds.py：只加东西的迁移才免掉上线前的备份，认不出来的一律当作会动数据。"""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "migration_adds.py"
MIGRATIONS = ROOT / "src" / "researchlib" / "migrations"
_spec = importlib.util.spec_from_file_location("migration_adds", SCRIPT)
migration_adds = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(migration_adds)


def _adds(sql: str) -> bool:
    found = migration_adds.statements(sql)
    return bool(found) and all(migration_adds.only_adds(statement) for statement in found)


@pytest.mark.parametrize(
    "sql",
    [
        "CREATE TABLE IF NOT EXISTS notes (id bigint PRIMARY KEY, said text NOT NULL DEFAULT ';');",
        "create table if not exists notes (\n  id bigint REFERENCES articles (id) ON DELETE CASCADE -- 跟着删\n)",
        "CREATE INDEX IF NOT EXISTS a_idx ON notes (id);\nCREATE UNIQUE INDEX IF NOT EXISTS b_idx ON notes (url);",
        "ALTER TABLE articles ADD COLUMN IF NOT EXISTS byline text NOT NULL DEFAULT '';",
        "ALTER TABLE a ADD COLUMN IF NOT EXISTS b numeric(10, 2), ADD COLUMN IF NOT EXISTS c text;",
        "ALTER TABLE a SET (autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_insert_scale_factor = 0.02);",
        "/* 说明：DELETE 的不在这 */ COMMENT ON COLUMN articles.byline IS '栏目；DROP 不了';",
    ],
)
def test_only_adds(sql):
    assert _adds(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "",
        "-- 只有注释",
        "UPDATE articles SET title = ''",
        "DELETE FROM articles",
        "INSERT INTO app_state VALUES (1)",
        "DROP TABLE notes",
        "TRUNCATE notes",
        "CREATE TABLE notes (id bigint)",
        "ALTER TABLE articles DROP COLUMN byline",
        "ALTER TABLE a SET (autovacuum_enabled = false, fillfactor = 70)",
        "ALTER TABLE a SET LOGGED",
        "ALTER TABLE articles ALTER COLUMN title TYPE varchar(10)",
        "ALTER TABLE a ADD COLUMN IF NOT EXISTS b text, DROP COLUMN c",
        "ALTER TABLE a ADD COLUMN IF NOT EXISTS b text, ALTER COLUMN c SET NOT NULL",
        "ALTER TABLE a ADD CONSTRAINT short CHECK (length(b) < 9)",
        "CREATE TABLE IF NOT EXISTS notes (id bigint); UPDATE articles SET title = ''",
        "DO $$ BEGIN DELETE FROM articles; END $$",
        "CREATE OR REPLACE FUNCTION f() RETURNS int LANGUAGE sql AS $$ SELECT 1 $$",
        "SELECT setval('a_seq', 1)",
        # 引号认错了会把后面的 DELETE 当成字：这几种写法一律不认。
        'COMMENT ON TABLE "a--b" IS NULL; DELETE FROM articles',
        "COMMENT ON TABLE a IS E'it\\'s'; DELETE FROM articles; --'",
        "COMMENT ON TABLE a IS 'x'; /* /* */ DELETE FROM articles; */",
    ],
)
def test_anything_else_may_change_data(sql):
    assert not _adds(sql)


def test_the_migrations_so_far():
    adds = {path.name for path in MIGRATIONS.glob("*.sql") if _adds(path.read_text(encoding="utf-8"))}
    assert {"045_filing_ledger.sql", "055_view_speaker.sql", "058_link_targets.sql", "061_byline.sql"} <= adds
    writes = {"014_llm_inputs.sql", "023_drop_demo_article.sql", "042_filing_kind.sql", "053_digest_points.sql"}
    assert not writes & adds


def test_the_exit_code_is_what_deploy_reads():
    def run(sql: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(SCRIPT)], input=sql, capture_output=True, text=True)

    assert run("CREATE TABLE IF NOT EXISTS notes (id bigint);").returncode == 0
    refused = run("CREATE TABLE IF NOT EXISTS notes (id bigint);\nDELETE FROM\n  notes;")
    assert refused.returncode == 1 and refused.stdout == "DELETE FROM notes\n"
    assert run("").returncode == 1
