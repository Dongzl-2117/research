"""出问题才提示：备份、试恢复、定时导入、夜间补齐、自动上线、后台重算、外链图片下载和 LLM 调用的最近结果。

每个任务把结果写进 DATA_DIR/status/<任务>.json：宿主机上的脚本（备份、试恢复、定时抓取、夜间补齐、自动上线）
在成功和失败时都写，进程里的后台重算和 LLM 调用由这里的函数写。notices() 只在出问题时
列出来，正常时是空的；首页不显示，值班助手跑 `research-status` 看。LLM 的提示按当时的提供方说（DeepSeek 或 Grok）。

文件格式：{"task": "backup", "ok": true, "at": "2026-10-20T03:17:42Z", "message": "…"}，
失败时另记上一次成功的时间 last_ok_at。

summary() 是给外面看的同一份状态（``GET /api/v1/status``）：云端的 AI 连不上 Mac mini，以前只能请人去跑
research-status。只给任务名、成没成功、时间，不带 message。
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

logger = logging.getLogger("researchlib.health")

STATUS_DIR = "status"

# 任务名 → (页面上的叫法, 多久没成功就算有问题；None 表示只看最近一次成没成功)
TASKS: dict[str, tuple[str, timedelta | None]] = {
    "backup": ("备份", timedelta(hours=36)),
    "restore-check": ("试恢复", timedelta(days=40)),
    "crawl-fangwei-mp": ("方伟公众号抓取", timedelta(hours=30)),
    "crawl-fangwei-zsxq": ("方伟星球抓取", timedelta(hours=30)),
    "crawl-gudujinhuati": ("孤独进化体抓取", timedelta(hours=50)),
    # 每天 08:30、20:30 各一次。隔了 30 小时还没成功，就是连续两次都没跑成。
    "crawl-latepost": ("晚点LatePost抓取", timedelta(hours=30)),
    # 每天 21:15 一次；没设 RSS 地址时也记成功（跳过）。
    "crawl-stratechery": ("Stratechery 抓取", timedelta(hours=50)),
    # 每天 22:10 一次。同一份连着三次没成、或者一家都没查到，才记成失败。
    "crawl-filings": ("公司财报抓取", timedelta(hours=50)),
    "nightly": ("夜间补齐", timedelta(hours=50)),
    "upkeep": ("后台重算", None),
    # 新地址大半下不来才写成失败（remote_images.fetch_status），只看最近一次。
    "fetch-images": ("外链图片下载", None),
    "deploy": ("自动上线", None),
    # 夜间补齐里不调模型重签对照回执（research-translate-resign）。有要调模型才补得上的篇时记成失败，只看最近一次。
    "translate-resign": ("中英对照重签", None),
    # 每晚问一次还够用几天（researchlib.llm_balance）。快用完了记成失败；连着三晚没问到算太久没成功。
    "llm-balance": ("DeepSeek 余额", timedelta(hours=80)),
    # 夜里更新「主要论点」这个月花了多少、到没到上限（researchlib.theses_spend）。到了上限不算出问题。
    "theses": ("主要论点更新", None),
    # 夜里照新资料改公司页，这个月花了多少、最近一次改了几家（company_page.page_spend）。到了上限不算出问题。
    "company-pages": ("公司页更新", None),
}
# LLM 连续失败这么多次才提示；凭证不可用（拿不到 key 或登录失效）马上提示。
LLM_FAILURES_TO_WARN = 3


def llm_reason(error: str) -> str:
    """模型接口为什么没答，只有这几个词。报错的原文里可能有地址、密钥的一截，不往外放。"""
    code = re.search(r"接口返回 (\d{3})", error)
    status = int(code[1]) if code else 0
    if status == 402:
        return "余额用完"
    if status in (401, 403):
        return "密钥不认"
    if status == 429 or status >= 500:
        return "接口太忙"
    return "连不上" if error.startswith("连不上") else "别的"


def status_path(data_dir: Path, task: str) -> Path:
    return Path(data_dir) / STATUS_DIR / f"{task}.json"


# scripts/deploy.sh 被容器里的 research-translate 或 research-ocr 挡住、要上线的提交 CI 又过了时，每一轮写一次
# 这个文件（内容是在等的提交）。research-translate 每译完一篇、research-ocr 每认完一张看一眼，在就停下让它上线。
# --loop 和全库重认自己不会很快跑完，以前一开就把之后合并的全挡在外面。上线时删掉；自动上线不跑了，
# 文件半小时没人重写就不算数。
DEPLOY_WAITING = ".deploy-waiting"
DEPLOY_WAITING_FRESH_S = 30 * 60


def deploy_waiting(data_dir: Path, now: float | None = None) -> str:
    """自动上线在等的提交（scripts/deploy.sh 半小时内写过 status/.deploy-waiting）；没在等就返回空字符串。"""
    path = Path(data_dir) / STATUS_DIR / DEPLOY_WAITING
    try:
        if (now if now is not None else time.time()) - path.stat().st_mtime > DEPLOY_WAITING_FRESH_S:
            return ""
        return path.read_text(encoding="utf-8", errors="replace").strip() or "main"
    except OSError:
        return ""


def read_status(data_dir: Path, task: str) -> dict | None:
    try:
        # 脚本在宿主机上写，万一截断了半个汉字也照样读出来，不能因此丢掉一条失败提示。
        data = json.loads(status_path(data_dir, task).read_bytes().decode("utf-8", errors="replace"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _now_iso(now: datetime | None = None) -> str:
    return (now or datetime.now(UTC)).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_status(data_dir: Path, task: str, ok: bool, message: str = "", **extra) -> None:
    """原子地写一个任务的状态。失败时保留上一次成功的时间。写不进去只记日志，不往外抛。"""
    path = status_path(data_dir, task)
    previous = read_status(data_dir, task) or {}
    payload = {"task": task, "ok": bool(ok), "at": _now_iso(), "message": (message or "")[:500]}
    if ok:
        payload["last_ok_at"] = payload["at"]
    elif previous.get("last_ok_at"):
        payload["last_ok_at"] = previous["last_ok_at"]
    payload.update(extra)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as exc:
        logger.warning("写状态文件失败 %s：%s", path, exc)


def parse_time(value) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _when(moment: datetime | None, zone_name: str) -> str:
    if moment is None:
        return ""
    return moment.astimezone(ZoneInfo(zone_name)).strftime("%m-%d %H:%M")


def _span(delta: timedelta) -> str:
    hours = delta.total_seconds() / 3600
    if hours < 48:
        return f"{max(1, int(hours))} 小时"
    return f"{int(hours // 24)} 天"


def notices(data_dir: Path, zone_name: str, now: datetime | None = None) -> list[str]:
    """出了问题的任务，每个一句话。没有问题返回空列表。"""
    moment = now or datetime.now(UTC)
    found: list[str] = []
    for task, (label, max_age) in TASKS.items():
        data = read_status(data_dir, task)
        if data is None:
            # 文件在、却读不出来（写坏了的 JSON）：以前当成没有这个任务，这条失败就不报了。
            if status_path(data_dir, task).exists():
                found.append(f"{label}的状态文件读不出来（{status_path(data_dir, task).name}），看日志")
            continue
        at = parse_time(data.get("at"))
        message = str(data.get("message") or "").strip()
        if not data.get("ok"):
            text = f"{label}{'' if task == 'llm-balance' else '失败'}（{_when(at, zone_name)}）"
            found.append(text + (f"：{message}" if message else ""))
        elif max_age is not None and at is not None and moment - at > max_age:
            found.append(f"{label}已经 {_span(moment - at)}没成功了（最近一次 {_when(at, zone_name)}）")
        if task == "backup" and data.get("ok") and data.get("warning"):
            found.append(f"备份完成时（{_when(at, zone_name)}）：{data['warning']}")
    llm = read_status(data_dir, "llm")
    if llm and not llm.get("ok"):
        since = parse_time(llm.get("since")) or parse_time(llm.get("at"))
        message = str(llm.get("message") or "").strip()
        # 旧状态文件没有 provider，按当时的 Grok 说；新写的都带。
        label = str(llm.get("provider") or "").strip() or "Grok"
        if llm.get("unavailable"):
            if label == "DeepSeek":
                found.append(
                    f"DeepSeek 凭证不可用（{_when(since, zone_name)} 起），摘要、观点和问库都停了："
                    "在 .env 或 compose 里填 DEEPSEEK_API_KEY。"
                )
            elif label == "Grok":
                found.append(
                    f"Grok 登录失效（{_when(since, zone_name)} 起），摘要、观点和问库都停了："
                    "在 Mac mini 上跑 docker compose exec app research-xai-login login 重新登录。"
                )
            else:
                found.append(
                    f"{label} 凭证不可用（{_when(since, zone_name)} 起），摘要、观点和问库都停了。"
                )
        elif int(llm.get("failures") or 0) >= LLM_FAILURES_TO_WARN:
            found.append(
                f"{label} 调用连续失败 {int(llm['failures'])} 次（{_when(since, zone_name)} 起）"
                + (f"：{message}" if message else "")
            )
    return found


def _iso(moment: datetime | None) -> str | None:
    return _now_iso(moment) if moment is not None else None


def summary(data_dir: Path, zone_name: str, now: datetime | None = None) -> dict:
    """给外面看的任务状态（``GET /api/v1/status``）：每个任务最近一次成没成功、什么时候、是不是太久没成功。

    state：ok、failed（最近一次失败）、stale（成功过，但超过了该有的间隔）、unreadable（状态文件读不出来）、
    unknown（这台机器上没跑过，不算问题）。problems 是 notices() 的条数，和 research-status 报的一致。
    不带 message：那是脚本错误输出的最后一行、模型接口的报错，里面可能有地址、路径、订阅凭证，网站是公开的。
    详情仍由 Mac mini 上的 research-status 和日志看。
    """
    moment = now or datetime.now(UTC)
    tasks: list[dict] = []
    for task, (label, max_age) in TASKS.items():
        entry: dict = {"task": task, "label": label}
        data = read_status(data_dir, task)
        if data is None:
            entry["state"] = "unreadable" if status_path(data_dir, task).exists() else "unknown"
            tasks.append(entry)
            continue
        at = parse_time(data.get("at"))
        if not data.get("ok"):
            entry["state"] = "failed"
        elif max_age is not None and at is not None and moment - at > max_age:
            entry["state"] = "stale"
        else:
            entry["state"] = "ok"
        entry["at"] = _iso(at)
        entry["last_ok_at"] = _iso(at if data.get("ok") else parse_time(data.get("last_ok_at")))
        if max_age is not None:
            entry["expected_within_hours"] = int(max_age.total_seconds() // 3600)
        if task == "backup" and data.get("ok") and data.get("warning"):
            # 备份成了，但完成时有要看的（目的盘快满了这类）；原话在 research-status 里。
            entry["warning"] = True
        if isinstance(data.get("days_left"), int):
            # 模型余额照最近的用法还够几天；还剩多少钱在 research-status 里。
            entry["days_left"] = data["days_left"]
        if task in ("theses", "company-pages"):
            # 这个月花了多少美元、上限多少、到了上限还有几家等下个月、最近一晚几家没答好（旧的照旧摆着）。
            entry.update({name: data[name] for name in ("spent_usd", "limit_usd", "waiting", "failed", "changed")
                         if name in data})
        tasks.append(entry)
    llm = read_status(data_dir, "llm")
    if llm is not None:
        failures = int(llm.get("failures") or 0)
        unavailable = bool(llm.get("unavailable"))
        bad = not llm.get("ok") and (unavailable or failures >= LLM_FAILURES_TO_WARN)
        entry = {
            "task": "llm",
            "label": f"{str(llm.get('provider') or '').strip() or 'Grok'} 调用",
            "state": "failed" if bad else "ok",
            "at": _iso(parse_time(llm.get("at"))),
            "failures": 0 if llm.get("ok") else failures,
        }
        if not llm.get("ok"):
            entry["since"] = _iso(parse_time(llm.get("since")) or parse_time(llm.get("at")))
            entry["unavailable"] = unavailable
            entry["reason"] = "没有凭证" if unavailable else llm_reason(str(llm.get("message") or ""))
        tasks.append(entry)
    return {
        "checked_at": _now_iso(moment),
        "problems": len(notices(data_dir, zone_name, now=moment)),
        "deploy_waiting": bool(deploy_waiting(data_dir)),
        "tasks": tasks,
    }


# —— LLM 调用的健康状况：连续失败计数 ——

_llm_lock = threading.Lock()
_llm_cache: dict[str, dict] = {}


def record_llm(
    data_dir: Path | None,
    *,
    ok: bool,
    error: str = "",
    unavailable: bool = False,
    provider: str = "",
) -> None:
    """每次 LLM 调用的最终结果。成功且之前也正常时什么都不写；失败才累计次数。

    以文件为准：网页进程和命令行进程各自记，以前按进程缓存，命令行把文件写成失败后网页进程缓存里还是正常，
    之后每次成功都不写，research-status 一直报失败；反过来也会多报连续失败的次数。
    状态文件只有几百字节，每次调用（几秒到几分钟）读一次不算什么。读不出来时用这个进程上次记的。
    """
    if data_dir is None:
        return
    key = str(data_dir)
    with _llm_lock:
        previous = read_status(data_dir, "llm") or _llm_cache.get(key) or {"ok": True}
        if ok:
            if previous.get("ok", True):
                _llm_cache[key] = previous
                return
            state = {"ok": True, "failures": 0}
            write_status(data_dir, "llm", True, failures=0, provider=provider)
        else:
            was_ok = previous.get("ok", True)
            failures = (0 if was_ok else int(previous.get("failures") or 0)) + 1
            since = _now_iso() if was_ok else (previous.get("since") or _now_iso())
            state = {"ok": False, "failures": failures, "since": since, "unavailable": unavailable}
            write_status(
                data_dir, "llm", False, error,
                failures=failures, since=since, unavailable=unavailable, provider=provider,
            )
        _llm_cache[key] = state


def reset_llm_cache() -> None:
    with _llm_lock:
        _llm_cache.clear()


def main(argv: list[str] | None = None) -> int:
    """值班助手看的那几句提示：没有要处理的退出码 0，有就逐条打出来、退出码 1。

        docker compose exec app research-status
    """
    if argv:
        raise SystemExit("research-status 不接受参数")
    from researchlib.config import Settings
    from researchlib.public_health import public_health_notice

    settings = Settings.from_env()
    found = notices(settings.data_dir, settings.display_timezone)
    # deploy.sh 写过发布记录的安装才检查其配置的站点；单独跑网页或读状态文件不会发网络请求。
    if os.environ.get("PUBLIC_BASE_URL") and (settings.data_dir / STATUS_DIR / ".deploy-last").is_file():
        public = public_health_notice(settings.public_base_url, os.environ.get("GIT_SHA", ""))
        if public:
            found.append(public)
    for text in found:
        print(text)
    if not found:
        print("没有要处理的")
    return 1 if found else 0
