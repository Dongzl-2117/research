"""存报告、取报告。公司页和接口只读，不调模型。"""

from __future__ import annotations

from psycopg.types.json import Jsonb

from researchlib.chunks import moved_links

STATUSES = ("ok", "draft", "failed")


def save(
    conn, company_id: int, version: int, *, status: str, model: str = "", body: str = "", cited: list | None = None,
    stats: dict | None = None, work: dict | None = None, error: str = "",
) -> int:
    if status not in STATUSES:
        raise ValueError(f"status 只能是 {'、'.join(STATUSES)}")
    row = conn.execute(
        """
        INSERT INTO company_reports (company_id, version, status, model, body, cited, stats, work, error, finished_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, now())
        RETURNING id
        """,
        (company_id, version, status, model, body, Jsonb(cited or []), Jsonb(stats or {}), Jsonb(work or {}), error),
    ).fetchone()
    conn.commit()
    return int(row["id"])


def latest(conn, company_id: int, *, status: str = "ok") -> dict | None:
    """这家公司最新的一份。status 给 None 是不论好坏、最新的那一份（维护的人看试写的结果用）。"""
    where = "company_id = %s" + ("" if status is None else " AND status = %s")
    params = (company_id,) if status is None else (company_id, status)
    return conn.execute(
        f"SELECT * FROM company_reports WHERE {where} ORDER BY created_at DESC, id DESC LIMIT 1", params
    ).fetchone()


def get(conn, report_id: int) -> dict | None:
    return conn.execute("SELECT * FROM company_reports WHERE id = %s", (report_id,)).fetchone()


def set_status(conn, report_id: int, status: str) -> bool:
    if status not in STATUSES:
        raise ValueError(f"status 只能是 {'、'.join(STATUSES)}")
    changed = conn.execute(
        "UPDATE company_reports SET status = %s WHERE id = %s AND status <> 'failed'", (status, report_id)
    ).rowcount
    conn.commit()
    return bool(changed)


def links(conn, row: dict) -> list[dict]:
    """出处，文章重切过的换成现在的地址（chunks.moved_links）。"""
    cited = [dict(item) for item in row.get("cited") or []]
    for at, url in moved_links(conn, cited).items():
        cited[at]["url"] = url
    return cited
