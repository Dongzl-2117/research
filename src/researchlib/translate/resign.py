"""中英对照夜间自检自修：重签过期回执（审核 T1、T3），删中文文章的误译、自动补只差几段的译文（12-22）。

回执过期不只因为改了清洗规则：同一来源的统计（重复出现的图、文末模板行）变了，旧文章的原文指纹也跟着变，
对照页悄悄退成「保留两份全文」。夜间下到新图、导入一批新文章都会这样，以前没有任务发现。
11-11 译完的那批译文里，AT&T、R&D 存成了「AT&T;」，也要重写一遍。

以前这条命令只重签、不花钱，要调模型才补得上的写进状态文件等人批。12-22 查出这样挂了一个多月的那篇（8326
《张小龙如何思考》）本来就是中文：开头一串飞书链接，判语言只看前 400 字，整篇当英文译过一遍，「译文」九成句子
和原文一字不差，页面放两遍中文；补译也只是请模型把中文再译成中文。Zhilin 当天要「自动纠察 自动纠错脚本
发现并修改这种问题」，所以每晚按顺序做三件事：

1. 中文文章带着译文的（整篇去掉网址，汉字至少是字母的两倍，``language.mostly_chinese``）：译文里一半以上的汉字
   原文里一字不差（``copied_share``），就删掉译文、译文检索块连向量，记下这篇是中文（``service.remove_translation``），
   以后不再进译制，每晚最多删 REMOVE_LIMIT 篇。整篇是中文、译文却不像照抄原文的，不删，报出来等人看。
   中英夹杂、英文占不少的不算中文，不碰（24036：贴一段英文再点评，汉字 375、字母 1,030，译文是正当的）。
2. 有这一版回执的译文，页面对不上（和 research-translate-inventory 同一套判断）、存着「&T;」这种认不得的实体、
   或者有段被当成标签吞掉了字的，按 ``translate_article(offline=True)`` 重签：要译的段全部能从回执复用、
   标题也有才写，一次模型也不调。
3. 有段要调模型才补得上的：只差几段（不超过 REPAIR_SEGMENTS）的当场调模型补，已有译文的段照旧复用，
   每晚最多 REPAIR_LIMIT 篇，一篇一般不到一分钱。差得多的、今晚补满了的、同一份原文已经拒过两次或还在
   失败冷却里的（``service.retry_blocked``），照旧列出来等人定（``research-translate --article-id …``）。

结果写进 DATA_DIR/status/translate-resign.json：还有要人定的篇（要调模型没补的、中文文章带着译文没删的、
补译没补好的、出错的）时记成失败，research-status 会报；删了的、补好的也记在里面。

    docker compose exec -T app research-translate-resign --dry-run     # 只列，不写库、不调模型
    docker compose exec -T app research-translate-resign --no-repair   # 只重签：不删、不调模型（12-22 以前的做法）
    docker compose exec -T app research-translate-resign               # 夜间补齐里每晚跑一次
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import UTC, datetime

from researchlib.config import Settings
from researchlib.db import connect, ensure_search_session
from researchlib.health import deploy_waiting, write_status
from researchlib.htmlentities import has_broken_entity
from researchlib.translate.cli import LOCK_NAME
from researchlib.translate.inventory import _page
from researchlib.translate.language import mostly_chinese
from researchlib.translate.llm import XaiLoginRequiredError, account_failure, metered
from researchlib.translate.provenance import ALIGNMENT_VERSION, SCHEMA_VERSION, pipeline_matches
from researchlib.translate.segments import unknown_elements
from researchlib.translate.service import (
    SITE_VISIBLE,
    SOURCE_CHANGE_REASONS,
    record_translation_failure,
    remove_translation,
    retry_blocked,
    translate_article,
)
from researchlib.visibility import visible_sql

TASK = "translate-resign"
# 自动补译：一篇最多差这么多段才当场补，每晚最多补这么多篇。一段一般几百个词，一篇只差几段的约几分钱以内。
REPAIR_SEGMENTS = 20
REPAIR_LIMIT = 5
# 中文文章的「译文」里，原文一字不差的汉字占到这么多，才算照抄、自动删。
COPIED_SHARE = 0.5
# 一晚最多删这么多篇中文误译。判法出了岔子也只错这么多篇，多出来的照旧报出来，状态文件里列着删了哪几篇。
REMOVE_LIMIT = 20
# 比照抄时按这么多个汉字一截：一截在原文里原样出现就算照抄的（挪了标点、换了空白不影响，改了一个字就不算）。
PIECE = 12

# 有这一版回执、原文没改过的译文（没译完的也算：先放英文的段照旧放英文，别的段重签）。
# 停用的来源不看（和待译队列一样）：网站不显示、译制也会跳过，报出来没人能处理（林文丰飞书 12-22 停用）。
CANDIDATES_SQL = f"""
    SELECT a.id, t.provenance->'pipeline' AS pipeline, coalesce(t.provenance->>'schema', '') AS receipt_schema
    FROM articles a
    JOIN sources s ON s.id = a.source_id AND s.enabled
    JOIN article_translations t ON t.article_id = a.id
    WHERE t.content_hash = a.content_hash
      AND a.duplicate_of IS NULL AND {visible_sql("a")} AND {SITE_VISIBLE}
      AND coalesce(t.provenance->>'schema', '') <> ''
    ORDER BY a.published_at DESC NULLS LAST, a.id DESC
"""

# 带着译文、正文里有汉字的篇（不管回执是哪一版）。英文文章正文一个汉字都没有，这一条正则就筛掉。
# 标了英文（raw_meta.language = en）的听标的：人看过、要留译文的，这样标。停用的来源不碰，库里的行留着。
TRANSLATED_HAN_SQL = f"""
    SELECT a.id, coalesce(nullif(a.body_text, ''), a.body_md, '') AS body, coalesce(t.body_text, '') AS zh_text
    FROM articles a
    JOIN sources s ON s.id = a.source_id AND s.enabled
    JOIN article_translations t ON t.article_id = a.id
    WHERE a.duplicate_of IS NULL AND {visible_sql("a")} AND {SITE_VISIBLE}
      AND coalesce(a.raw_meta->>'language', '') <> 'en'
      AND coalesce(nullif(a.body_text, ''), a.body_md, '') ~ '[一-鿿]'
      AND (%(ids)s::bigint[] IS NULL OR a.id = ANY(%(ids)s::bigint[]))
    ORDER BY a.id
"""

# 同一份原文、同一版检查下的拒绝和请求失败，和待译队列算冷却用的是同一批（中途原文被改的不算）。
ATTEMPTS_SQL = """
    SELECT ta.status, ta.created_at
    FROM translation_attempts ta
    JOIN articles a ON a.id = ta.article_id
    WHERE ta.article_id = %s AND ta.alignment_version = %s
      AND ta.content_hash IS NOT DISTINCT FROM a.content_hash
      AND ta.status IN ('rejected', 'failed')
      AND NOT (ta.status = 'rejected' AND ta.reason = ANY(%s))
"""


def _han(text: str) -> str:
    return "".join(ch for ch in text or "" if "\u4e00" <= ch <= "\u9fff")


def copied_share(zh_text: str, original: str) -> float:
    """译文里的汉字有多少在原文里一字不差：译文的汉字按 PIECE 个一截，数有几截在原文里原样出现。

    英文原文的译文是 0；把中文当英文「译」出来的，模型大多原样抄回来（8326 是 0.93）。
    不到一截汉字的译文算 1：它没给读者添什么。
    """
    target = _han(zh_text)
    if len(target) < PIECE:
        return 1.0
    source = _han(original)
    seen = {source[index:index + PIECE] for index in range(len(source) - PIECE + 1)}
    pieces = [target[index:index + PIECE] for index in range(0, len(target) - PIECE + 1, PIECE)]
    return sum(piece in seen for piece in pieces) / len(pieces)


def misjudged(body: str, zh_text: str) -> str:
    """中文文章带着译文：'copied'（译文照抄原文，删）、'rewritten'（不像照抄，报）；不是中文文章交回空字符串。"""
    if not mostly_chinese(body):
        return ""
    return "copied" if copied_share(zh_text, body) >= COPIED_SHARE else "rewritten"


def chinese_with_translation(conn, ids: list[int] | None = None) -> list[tuple[int, str]]:
    """[(文章 id, misjudged 的结论)]：整篇是中文、却带着译文的篇。只读。"""
    conn.rollback()
    conn.execute("SET TRANSACTION READ ONLY")
    try:
        rows = conn.execute(TRANSLATED_HAN_SQL, {"ids": ids}).fetchall()
    finally:
        conn.rollback()
    found = []
    for row in rows:
        verdict = misjudged(row["body"] or "", row["zh_text"] or "")
        if verdict:
            found.append((int(row["id"]), verdict))
    return found


def swallowed(provenance: dict | None) -> bool:
    """回执里有段多出原文没有的、不是 HTML 元素的标签：原文写着的「&lt;…&gt;」被当成标签吞掉了一截字。"""
    for item in (provenance or {}).get("segments") or []:
        try:
            if set(unknown_elements(item["target"])) - set(unknown_elements(item["source"])):
                return True
        except (KeyError, TypeError):
            continue
    return False


def why(conn, article_id: int, settings) -> str:
    """这一篇为什么要重签；不用重签返回空字符串。"""
    row = conn.execute(
        "SELECT body_html, provenance FROM article_translations WHERE article_id = %s", (article_id,)
    ).fetchone()
    if row is None:
        return ""
    if has_broken_entity(row["body_html"] or ""):
        return "entities"
    if swallowed(row["provenance"]):
        return "swallowed"
    category, reason, _echoes, _copies = _page(conn, article_id, settings)
    if category != "mapped":
        return f"unmapped:{reason or category}"
    return ""


def _try_lock(conn, article_id: int) -> bool:
    row = conn.execute(
        "SELECT pg_try_advisory_lock(hashtext(%s), %s) AS locked", (LOCK_NAME, article_id)
    ).fetchone()
    conn.commit()
    return bool(row and row["locked"])


def _unlock(conn, article_id: int) -> None:
    try:
        conn.execute("SELECT pg_advisory_unlock(hashtext(%s), %s)", (LOCK_NAME, article_id))
        conn.commit()
    except Exception:  # noqa: BLE001 — 连接坏了锁随会话一起没了
        conn.rollback()


def _retry_blocked(conn, article_id: int) -> bool:
    """同一份原文已经拒过两次，或者上一次失败还在冷却里：今晚先别花钱。"""
    try:
        rows = conn.execute(ATTEMPTS_SQL, (article_id, ALIGNMENT_VERSION, list(SOURCE_CHANGE_REASONS))).fetchall()
    finally:
        conn.rollback()
    return retry_blocked([(row["status"], row["created_at"]) for row in rows], now=datetime.now(UTC))


def _repair(conn, settings, article_id: int, say) -> str:
    """调模型补这一篇没法复用的那几段，别的段照旧复用。交回 repaired、partial、failed，
    或者 account（欠费、鉴权被拒、没配密钥、要重新登录：换哪一篇都一样，今晚别再补）。"""
    begun = time.monotonic()
    with metered() as usage:
        try:
            result = translate_article(conn, article_id, data_dir=settings.data_dir)
        except Exception as exc:  # noqa: BLE001 — 一篇补不上不影响别的篇
            conn.rollback()
            if isinstance(exc, XaiLoginRequiredError) or account_failure(exc):
                say(f"#{article_id} 没补：{exc}")
                return "account"
            try:
                # 记进 translation_attempts：拒满两次就停、请求失败按次数拉长冷却，不会每晚重付钱。
                record_translation_failure(conn, article_id, exc)
            except Exception:  # noqa: BLE001
                conn.rollback()
            say(f"#{article_id} 自动补译出错：{type(exc).__name__}: {exc}")
            return "failed"
    spent = f"，{usage.describe()}" if usage.requests else ""
    gaps = f"，还有 {result.untranslated} 段先放英文" if result.untranslated else ""
    say(f"#{article_id} 自动补译：{result.status}{gaps}{spent}，用时 {time.monotonic() - begun:.0f} 秒")
    if result.stop_batch:
        return "account"
    return "repaired" if result.status == "translated" else "partial"


def run(conn, settings, *, ids: list[int] | None = None, dry_run: bool = False, limit: int | None = None,
        repair: bool = True, repair_limit: int = REPAIR_LIMIT, repair_segments: int = REPAIR_SEGMENTS,
        remove_limit: int = REMOVE_LIMIT, say=print) -> dict:
    """先删中文文章的误译，再逐篇看、能重签的重签，只差几段的补译。返回各类的 id。

    repair 为假时不删、不调模型：中文文章带着译文的、要调模型的都只列出来（12-22 以前的做法）。
    """
    found: dict[str, list] = {
        "resigned": [], "needs-model": [], "failed": [], "busy": [],
        "removed": [], "chinese": [], "repaired": [], "repair-failed": [],
    }
    reasons: dict[int, str] = {}

    def stop_for_deploy() -> bool:
        if not dry_run and deploy_waiting(settings.data_dir):
            say("自动上线在等新提交：先停下，下次接着来")
            found["stopped"] = True
            return True
        return False

    # 一、中文文章带着译文的。
    for article_id, verdict in chinese_with_translation(conn, ids):
        reasons[article_id] = f"chinese:{verdict}"
        full = len(found["removed"]) >= remove_limit
        if verdict != "copied" or not repair or dry_run or full:
            found["chinese"].append(article_id)
            note = (
                "译文不像照抄原文，没自动删" if verdict != "copied"
                else "译文照抄原文，正式跑会删" if dry_run
                else "译文照抄原文；--no-repair 不删" if not repair
                else f"译文照抄原文；今晚已经删了 {remove_limit} 篇，下一晚接着删"
            )
            say(f"#{article_id} 是中文文章，却带着译文（{note}）")
            continue
        if stop_for_deploy():
            break
        if not _try_lock(conn, article_id):
            found["busy"].append(article_id)
            continue
        try:
            remove_translation(conn, article_id)
        except Exception as exc:  # noqa: BLE001 — 一篇删不了不影响别的篇
            conn.rollback()
            found["failed"].append(article_id)
            say(f"#{article_id} 删误译出错：{type(exc).__name__}: {exc}")
            continue
        finally:
            _unlock(conn, article_id)
        found["removed"].append(article_id)
        say(f"#{article_id} 是中文文章，删掉了当成英文译出来的译文，记成中文")
    if found.get("stopped"):
        found["checked"] = 0
        found["reasons"] = {str(key): value for key, value in reasons.items()}
        return found

    # 二、重签；三、只差几段的补译。
    settled = set(found["removed"]) | set(found["chinese"])
    if ids is None:
        conn.execute("SET TRANSACTION READ ONLY")
        rows = conn.execute(CANDIDATES_SQL).fetchall()
        conn.rollback()
        ids = [int(row["id"]) for row in rows
               if row["receipt_schema"] == str(SCHEMA_VERSION) and pipeline_matches(row["pipeline"])]
    ids = [article_id for article_id in ids if article_id not in settled]
    checked = 0
    started = time.monotonic()
    out_of_credit = False
    for number, article_id in enumerate(ids, 1):
        done = len(found["resigned"]) + len(found["needs-model"]) + len(found["repaired"]) + len(found["repair-failed"])
        if limit is not None and done >= limit:
            break
        if stop_for_deploy():
            break
        checked += 1
        try:
            reason = why(conn, article_id, settings)
        except Exception as exc:  # noqa: BLE001 — 一篇看不了不影响别的篇
            conn.rollback()
            found["failed"].append(article_id)
            say(f"#{article_id} 看不了：{type(exc).__name__}: {exc}")
            continue
        finally:
            conn.rollback()
        if number % 200 == 0:
            say(f"  看了 {number}/{len(ids)} 篇，{time.monotonic() - started:.0f} 秒")
        if not reason:
            continue
        reasons[article_id] = reason
        if dry_run:
            found.setdefault("would", []).append(article_id)
            say(f"#{article_id} 要重签（{reason}）")
            continue
        if not _try_lock(conn, article_id):
            found["busy"].append(article_id)
            continue
        try:
            try:
                result = translate_article(conn, article_id, data_dir=settings.data_dir, offline=True)
            except Exception as exc:  # noqa: BLE001 — 一篇出错不停
                conn.rollback()
                found["failed"].append(article_id)
                say(f"#{article_id} 重签出错（{reason}）：{type(exc).__name__}: {exc}")
                continue
            if result.status != "skipped":
                found["resigned"].append(article_id)
                say(f"#{article_id} 重签了（{reason}）")
                continue
            if result.reason == "already Chinese":
                # 标了中文、或者开头就是中文，却带着译文、页面又对不上：不像照抄的上面没删，报出来等人看。
                found["chinese"].append(article_id)
                reasons[article_id] = f"chinese:{reason}"
                say(f"#{article_id} 是中文文章，却带着译文（{reason}）")
                continue
            if result.reason in ("not found", "source disabled"):
                # 列完名单以后文章删了、来源停用了：网站不再显示，不用处理，也不报。
                say(f"#{article_id} 跳过（{result.reason}）")
                continue
            wanted = result.untranslated
            slots_left = repair_limit - len(found["repaired"]) - len(found["repair-failed"])
            hold = ""
            if result.reason != "needs-model":
                hold = f"译制交回「{result.reason}」，补译帮不上"
            elif not repair:
                hold = "只重签"
            elif out_of_credit:
                hold = "今晚补译遇到欠费或鉴权问题，先停"
            elif wanted > repair_segments:
                hold = f"差 {wanted} 段，超过自动补的 {repair_segments} 段"
            elif slots_left <= 0:
                hold = f"今晚已经补了 {repair_limit} 篇"
            elif _retry_blocked(conn, article_id):
                hold = "同一份原文拒过两次，或者上次失败还在冷却里"
            if hold:
                found["needs-model"].append(article_id)
                say(f"#{article_id} 要调模型才补得上（{reason}，{wanted} 段；{hold}）")
                continue
            outcome = _repair(conn, settings, article_id, say)
            if outcome == "repaired":
                found["repaired"].append(article_id)
            elif outcome == "account":
                out_of_credit = True
                found["needs-model"].append(article_id)
            else:
                found["repair-failed"].append(article_id)
        finally:
            _unlock(conn, article_id)
    found["checked"] = checked
    found["reasons"] = {str(key): value for key, value in reasons.items()}
    return found


def _ids(values: list[int]) -> str:
    return "、".join(f"#{value}" for value in values[:10]) + ("…" if len(values) > 10 else "")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="中英对照自检自修：删中文文章的误译、不调模型重签、只差几段的自动补译；要人定的列出来"
    )
    parser.add_argument("--article-id", type=int, action="append", default=[], help="只看这几篇，可重复")
    parser.add_argument("--dry-run", action="store_true", help="只列出要处理的篇，不写库、不调模型、不写状态文件")
    parser.add_argument("--limit", type=int, default=None, help="最多重签、补译或列出这么多篇")
    parser.add_argument("--no-repair", action="store_true", help="只重签：不删误译、不调模型补译，要做的都列出来")
    parser.add_argument("--repair-limit", type=int, default=REPAIR_LIMIT,
                        help=f"这一次最多自动补译几篇，默认 {REPAIR_LIMIT}")
    parser.add_argument("--repair-segments", type=int, default=REPAIR_SEGMENTS,
                        help=f"一篇最多差几段才自动补译，默认 {REPAIR_SEGMENTS}；差得多的列出来等人定")
    parser.add_argument("--remove-limit", type=int, default=REMOVE_LIMIT,
                        help=f"这一次最多删几篇中文误译，默认 {REMOVE_LIMIT}；多的列出来，下一次接着删")
    args = parser.parse_args(argv)
    settings = Settings.from_env()
    conn = connect(settings)
    try:
        ensure_search_session(conn)
        conn.commit()
        found = run(conn, settings, ids=list(dict.fromkeys(args.article_id)) or None, dry_run=args.dry_run,
                    limit=args.limit, repair=not args.no_repair, repair_limit=max(args.repair_limit, 0),
                    repair_segments=max(args.repair_segments, 0), remove_limit=max(args.remove_limit, 0),
                    say=lambda text: print(text, flush=True))
    finally:
        conn.close()
    if args.dry_run:
        print(f"看了 {found['checked']} 篇，要重签 {len(found.get('would', []))} 篇，"
              f"中文文章带着译文 {len(found['chinese'])} 篇")
        return 0
    needs, failed, chinese = found["needs-model"], found["failed"], found["chinese"]
    removed, repaired, repair_failed = found["removed"], found["repaired"], found["repair-failed"]
    line = (f"看了 {found['checked']} 篇：重签 {len(found['resigned'])} 篇，自动补译 {len(repaired)} 篇，"
            f"删中文误译 {len(removed)} 篇；要调模型没补 {len(needs)} 篇，补译没补好 {len(repair_failed)} 篇，"
            f"中文文章带着译文没删 {len(chinese)} 篇，出错 {len(failed)} 篇，别处正在译跳过 {len(found['busy'])} 篇")
    print(line)
    left = needs + repair_failed
    if left:
        print("要调模型的（要补就跑）：research-translate "
              + " ".join(f"--article-id {article_id}" for article_id in left))
    if not found.get("stopped"):
        problems = []
        if needs:
            problems.append(f"{len(needs)} 篇对照页要调模型才补得上、没自动补（{_ids(needs)}）")
        if repair_failed:
            problems.append(f"{len(repair_failed)} 篇自动补译没补好（{_ids(repair_failed)}）")
        if chinese:
            problems.append(f"{len(chinese)} 篇中文文章带着译文、没自动删（{_ids(chinese)}）")
        if failed:
            problems.append(f"{len(failed)} 篇出错")
        problem = "；".join(problems)
        if problem:
            problem += "，见 research-translate-resign 的输出"
        write_status(settings.data_dir, TASK, not problem, problem or line,
                     needsModel=needs, failed=failed, resigned=len(found["resigned"]),
                     repaired=repaired, repairFailed=repair_failed, removed=removed, chinese=chinese)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
