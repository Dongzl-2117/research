"""读原文：引用落到正文那一段。长文取段落。Grok 调用的重试、分批容错。论点地图的解析和对照。"""

import io
import json
import time
import urllib.error
from datetime import UTC, datetime, timedelta

import pytest

from researchlib import health, theses
from researchlib import llm as llm_module
from researchlib.chunks import make_chunks
from researchlib.config import Settings
from researchlib.excerpt import GAP, VIEWS_LIMIT, digest_input, old_reader_dropped, view_windows
from researchlib.llm import LLMError, chat
from researchlib.render import render_body
from researchlib.translate.pair import stamp_paragraph_ids
from researchlib.web.quoting import mark_quoted


def _article_html(body_md: str) -> str:
    return stamp_paragraph_ids(str(render_body(body_md, {})))


def test_quoted_chunk_is_marked_in_the_rendered_body():
    paragraphs = [
        f"第 {index} 段：腾讯第 {index} 个季度的广告收入和视频号库存都在变化，" + "具体的经营数据见财报。" * 18
        for index in range(1, 13)
    ]
    body = "## 广告\n\n" + "\n\n".join(paragraphs[:5]) + "\n\n![](pic.png)\n\n" + "\n\n".join(paragraphs[5:])
    chunks = make_chunks("腾讯", body)
    assert len(chunks) >= 3
    html = _article_html(body)
    target = chunks[1][1]
    marked, found = mark_quoted(html, target)
    assert found
    quoted = [block for block in marked.split("</p>") if "is-quoted" in block]
    lines = target.split("\n")
    # 标上的正好是这一块的几段：每段的开头都在块里，块的每段也都标上了。
    assert len(quoted) == len(lines)
    assert all(any(line[:12] in block for line in lines) for block in quoted)
    assert mark_quoted(html, "这段话正文里根本没有出现过，模型也不该编出来。") == (html, False)
    # 引用块跨过一张缺图的段落也接得上。
    across = next(text for _heading, text in chunks if "第 5 段" in text and "第 6 段" in text) if any(
        "第 5 段" in text and "第 6 段" in text for _heading, text in chunks
    ) else None
    if across is not None:
        marked, found = mark_quoted(html, across)
        assert found and marked.count("is-quoted") == len(across.split("\n"))


def test_short_paragraph_that_only_looks_like_the_start_is_skipped():
    real = "腾讯的广告业务这一季度继续增长，视频号的广告库存也在增加，商家投放往这里挪。"
    html = (
        "<p>腾讯的广告业务</p><p>别的内容完全不一样，讲的是美团的骑手补贴和配送成本。</p>"
        f"<p>{real}</p>"
    )
    marked, found = mark_quoted(html, real)
    assert found and marked.count("is-quoted") == 1
    assert f'<p class="is-quoted">{real}</p>' in marked
    # 块真的从一个小标题似的短段开始、后面接得上，照样标上。
    lead = "<p>一、广告业务</p><p>" + real + "</p>"
    marked, found = mark_quoted(lead, "一、广告业务\n" + real)
    assert found and marked.count("is-quoted") == 2


def test_digest_input_keeps_opening_ending_and_section_heads():
    chunks = [(f"第{index // 10}节", f"第 {index} 块。" + "字" * 590) for index in range(200)]
    body = "\n".join(text for _heading, text in chunks)
    text, reduced = digest_input(body, chunks, limit=30000)
    assert reduced and len(text) <= 32000
    assert "第 0 块。" in text and "第 199 块。" in text and GAP.strip() in text
    assert "## 第10节" in text  # 中间的小节开头也在
    short, cut = digest_input("短文。", [("", "短文。")], limit=30000)
    assert (short, cut) == ("短文。", False)


def test_views_follow_the_companies():
    chunks = [("", f"第 {index} 块讲别的。" + "字" * 600) for index in range(120)]
    chunks[90] = ("", "第 90 块：拼多多的 Temu 在美国被加了关税，半托管模式毛利被压。")
    body = "\n".join(text for _heading, text in chunks)
    text = "".join(view_windows(body, chunks, ["拼多多", "PDD", "Temu"]))
    assert "第 90 块：拼多多" in text and "第 91 块" in text
    assert "第 0 块" in text and "第 119 块" in text and "第 50 块" not in text
    assert not old_reader_dropped(body, chunks, ["拼多多", "PDD", "Temu"])


def _marked(count: int, size: int, company: str = "腾讯") -> list[tuple[str, str]]:
    return [(f"第{index // 10}节", f"〔{index}〕{company}" + "字" * size) for index in range(count)]


def test_long_article_is_read_to_the_end():
    """7 万字以上、通篇都在谈这家公司：以前装满 6 块 12000 字就停，后三分之一连同结论不读。"""
    chunks = _marked(110, 990)
    chunks[-1] = ("结论", "〔109〕结论：腾讯的广告还有空间，这是全文最后的判断。")
    body = "\n".join(text for _heading, text in chunks)
    assert len(body) > 100000 and old_reader_dropped(body, chunks, ["腾讯"])
    windows = view_windows(body, chunks, ["腾讯"])
    text = "".join(windows)
    assert all(f"〔{index}〕" in text for index in range(110)) and "全文最后的判断" in text
    # 块数还是 6 块上下：每块放大，不超过一次能读的量。
    assert len(windows) <= 7 and all(len(window) <= VIEWS_LIMIT for window in windows)


def test_very_long_article_gets_more_windows_instead_of_losing_paragraphs():
    chunks = _marked(260, 990)
    body = "\n".join(text for _heading, text in chunks)
    windows = view_windows(body, chunks, ["腾讯"])
    text = "".join(windows)
    assert all(f"〔{index}〕" in text for index in range(260))
    assert len(windows) > 6 and all(len(window) <= VIEWS_LIMIT for window in windows)


def test_one_huge_block_is_split_not_replaced():
    """整篇的图片文字常是一块好几万字：以前超过 30000 字的这一块被换成按公司重选的片段，图里的字没读到。"""
    chunks = [("", "开头。"), ("", "腾讯的广告。" + "字" * 3000)]
    ocr = "".join(f"〔图{index}〕" + "字" * 500 + "\n" for index in range(100))
    chunks.append(("图片里的字", ocr))
    body = "\n".join(text for _heading, text in chunks)
    assert old_reader_dropped(body, chunks, ["腾讯"])
    windows = view_windows(body, chunks, ["腾讯"])
    text = "".join(windows)
    assert all(f"〔图{index}〕" in text for index in range(100))
    assert all(len(window) <= VIEWS_LIMIT for window in windows)


def test_text_without_blocks_is_split_whole():
    body = "\n".join(f"〔{index}〕" + "字" * 990 for index in range(100))
    assert old_reader_dropped(body, [], ["腾讯"])
    text = "".join(view_windows(body, [], ["腾讯"]))
    assert all(f"〔{index}〕" in text for index in range(100))


def test_long_article_that_mentions_the_company_a_few_times_was_read_in_full_before():
    """选中的段落装得进 6 块的，旧读法也读全了，旧判断不用重抽。"""
    chunks = _marked(60, 990, company="别家") + [("", f"〔腾讯{index}〕腾讯" + "字" * 990) for index in range(20)]
    body = "\n".join(text for _heading, text in chunks)
    assert len(body) > 75000 and not old_reader_dropped(body, chunks, ["腾讯"])
    text = "".join(view_windows(body, chunks, ["腾讯"]))
    assert all(f"〔腾讯{index}〕" in text for index in range(20)) and "〔30〕" not in text


def _write_oauth(path, access="oauth-access") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "access_token": access,
                "refresh_token": "refresh-token",
                "token_type": "Bearer",
                "expires_at": time.time() * 1000 + 3_600_000,
                "obtained_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 60)),
                "needs_login": False,
                "last_error": None,
            }
        ),
        encoding="utf-8",
    )


@pytest.fixture(autouse=True)
def _no_shared_oauth(tmp_path, monkeypatch):
    # 别读到机器上真实的共用 OAuth 文件。留下 API key，确认调用不会拿它当凭证。
    monkeypatch.setenv("RESEARCH_LLM_PROVIDER", "grok")
    monkeypatch.setenv("XAI_OAUTH_TOKEN_PATH", str(tmp_path / "missing-oauth.json"))
    monkeypatch.setenv("XAI_API_KEY", "test-key-should-not-be-used")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("XAI_MAX_TOKENS", raising=False)
    monkeypatch.delenv("LLM_MAX_TOKENS", raising=False)


def _settings(tmp_path, monkeypatch) -> Settings:
    token = tmp_path / "secrets" / "xai-oauth.json"
    _write_oauth(token)
    monkeypatch.setenv("XAI_OAUTH_TOKEN_PATH", str(token))
    return Settings.from_env(
        {
            "DATABASE_URL": "postgresql://unused/research_test",
            "DATA_DIR": str(tmp_path),
            "RESEARCH_LLM_PROVIDER": "grok",
            "XAI_OAUTH_TOKEN_PATH": str(token),
        }
    )


def _http_error(code: int, headers=None) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://api.x.ai/v1/chat/completions", code, "err", headers, io.BytesIO(b"busy"))


def test_chat_retries_transient_errors_then_succeeds(tmp_path, monkeypatch):
    health.reset_llm_cache()
    calls = []
    outcomes = [_http_error(429), urllib.error.URLError(ConnectionResetError("reset")),
                {"choices": [{"message": {"content": "好"}}], "model": "grok-test"}]

    def fake_post(_settings, token, payload):
        calls.append((token, payload))
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    sleeps = []
    monkeypatch.setattr(llm_module, "_post", fake_post)
    monkeypatch.setattr(llm_module.time, "sleep", sleeps.append)
    assert chat(_settings(tmp_path, monkeypatch), [{"role": "user", "content": "hi"}]) == ("好", "grok-test")
    assert calls[-1][0] == "oauth-access"
    assert "test-key" not in calls[-1][0]
    assert len(calls) == 3 and sleeps == list(llm_module.RETRY_DELAYS[: len(sleeps)])
    health.reset_llm_cache()


def test_chat_does_not_retry_bad_requests_or_timeouts(tmp_path, monkeypatch):
    health.reset_llm_cache()
    settings = _settings(tmp_path, monkeypatch)
    for error in (_http_error(400), TimeoutError("read timed out"),
                  urllib.error.URLError(TimeoutError("connect timed out"))):
        calls = []

        def fake_post(_settings, _token, _payload, error=error, calls=calls):
            calls.append(1)
            raise error

        monkeypatch.setattr(llm_module, "_post", fake_post)
        monkeypatch.setattr(llm_module.time, "sleep", lambda _s: None)
        with pytest.raises(LLMError):
            chat(settings, [{"role": "user", "content": "hi"}])
        assert len(calls) == 1
    # 三次失败都记下来了，首页会提示。
    assert health.read_status(tmp_path, "llm")["failures"] == 3
    health.reset_llm_cache()


def _view(article_id, author, stance, days_ago, judgment="判断", quote=""):
    published = datetime(2026, 10, 1, tzinfo=UTC) - timedelta(days=days_ago)
    return {
        "article_id": article_id,
        "author": author,
        "stance": stance,
        "judgment": judgment,
        "mechanism": "",
        "risks": [],
        "falsifiers": [],
        "quote": quote,
        "content_hash": f"h{article_id}",
        "date": published.strftime("%Y-%m-%d"),
        "published_at": published,
    }


def test_theses_mark_shift_only_when_opposing_statements_can_be_ordered():
    yes = "公司毛利率将上升"
    no = "公司毛利率将下降"
    views = [
        _view(1, "作者甲", "positive", 0, judgment=yes, quote=yes + "，海外成本回落。"),
        _view(2, "作者甲", "negative", 0, judgment=no, quote=no + "，原料价格还在涨。"),
        _view(3, "作者乙", "positive", 40, judgment="新品多了，" + yes, quote="新品多了，" + yes),
    ]
    row = {"theses": [{"title": yes, "for": ["v1", "v3"], "against": ["v2"]}]}

    def shifted():
        result, = theses.present(row, views)
        assert (result["for"]["count"], result["against"]["count"]) == (2, 1)
        return result["shifted"]

    views[0]["published_at"] = None
    views[0]["date"] = "日期不详"
    assert shifted() == []
    views[0]["date"] = views[1]["date"]
    views[0]["published_at"] = views[1]["published_at"]
    views[0]["time_known"] = views[1]["time_known"] = True
    assert shifted() == []
    views[1]["published_at"] += timedelta(hours=1)
    assert shifted() == ["作者甲"]
    views[0]["time_known"] = False
    assert shifted() == []


def test_one_author_on_both_sides_is_a_change_of_mind_not_a_disagreement():
    """分歧里点名的两边都是同一位作者，页面上写「前后说法不一」。两边各有别人，或者点到的几篇都在反对，还是分歧。"""
    views = [
        _view(1, "作者甲", "positive", 40, judgment="公司毛利率将上升", quote="公司毛利率将上升"),
        _view(2, "作者甲", "negative", 0, judgment="公司毛利率将下降", quote="公司毛利率将下降"),
        _view(3, "作者乙", "negative", 5, judgment="原料一直涨价，毛利率守不住", quote="原料一直涨价，毛利率守不住"),
    ]

    def told(text, against=("v2", "v3")):
        row = {"theses": [{"title": "公司毛利率将上升", "for": ["v1"], "against": list(against), "disagreement": text}]}
        result, = theses.present(row, views)
        assert result["disagreement"] == text
        return result["changed_mind"]

    assert told("v1 认为毛利率将上升，因为成本回落；v2 认为将下降，因为原料涨价。") == "作者甲"
    assert told("v1 认为毛利率将上升，因为成本回落；v3 认为将下降，因为原料涨价。") == ""
    assert told("v2 认为毛利率将下降，因为原料涨价。") == ""
    assert told("v1 认为将上升；v99 认为将下降。") == ""


def test_theses_keep_the_models_sides_and_drop_what_is_about_something_else():
    # views_for 给的是新的在前。空白判断不进输入。
    views = [
        _view(14, "孤独进化体", "positive", 5, judgment="视频号广告库存还在涨", quote="视频号广告库存还在涨"),
        _view(13, "方伟", "negative", 10, judgment="关税把半托管的毛利吃掉了", quote="关税把半托管的毛利吃掉了"),
        _view(12, "乘风破浪", "negative", 100, judgment="Temu 的关税成本抬高，毛利承压", quote="Temu 的关税成本抬高"),
        _view(11, "方伟", "positive", 300, judgment="关税影响有限，Temu 毛利还能守住", quote="Temu 毛利还能守住"),
        _view(10, "方伟", "neutral", 1, judgment="关税和毛利先观察，Temu 先不说", quote="关税和毛利先观察"),
        _view(9, "方伟", "", 2, judgment="   "),
        _view(8, "晚点LatePost", "neutral", 120, judgment="半托管把关税转给商家，毛利变薄", quote="把关税转给商家"),
    ]
    real = [view for view in views if theses.is_real_view(view)]
    text, used = theses.build_input(real)
    assert text.index("[v11]") < text.index("[v14]") and len(used) == 6
    assert all(view["article_id"] != 9 for view in used)
    reply = (
        '{"theses": [{"title": "Temu 的关税风险", "mechanism": "半托管毛利被关税吃掉",'
        ' "for": ["v12", "v13", "v14", "v10", "v9", "v99", "v8"], "against": ["v11"]},'
        ' {"title": "只有一篇的论点", "for": ["v11"]}]}'
    )
    parsed = theses.parse_theses(reply, views, company="拼多多")
    # 讲别的事的、先观察的、空白的、编号不存在的不要。对公司的总态度是中性的照收：它同意的是这条论点。
    assert len(parsed) == 1
    assert parsed[0]["title"] == "Temu 的关税风险"
    assert set(parsed[0]["for"]) == {8, 12, 13}
    assert parsed[0]["against"] == [11]
    assert parsed[0]["judgment"] and parsed[0]["sources"]
    shown = theses.present({"theses": parsed}, views, "拼多多")
    assert shown[0]["key"] == "t1" and shown[0]["for"]["count"] == 3 and shown[0]["against"]["count"] == 1
    assert shown[0]["against"]["latest"]["article_id"] == 11 and shown[0]["shifted"] == ["方伟"]
    assert sorted(shown[0]["articles"]) == [8, 11, 12, 13] and shown[0]["quiet_quotes"] == []
    assert shown[0]["sources"] and shown[0]["sources"][0]["article_id"] in {11, 12, 13}
    with pytest.raises(LLMError):
        theses.parse_theses("没有 JSON", views)


def _sources(**sides):
    """support=[1, 2], oppose=[3] 写成模型交回的 sources。"""
    return [{"id": f"v{ref}", "side": side} for side, refs in sides.items() for ref in refs]


def _parsed(views, *given, company=""):
    return theses.parse_theses(json.dumps({"theses": given}), views, company=company)


def test_the_side_is_the_models_not_what_the_words_suggest():
    """12-25 以前程序见到「不」「没有」后面跟着论点里的词就改成反对，见到一样的词就改成同意。"""
    views = [
        _view(1, "作者甲", "positive", 1, judgment="新品牌再多也不影响复购，信任还在", quote="新品牌再多也不影响复购"),
        _view(2, "作者乙", "positive", 2, judgment="复购靠信任，没有哪家渠道抢得走", quote="没有哪家渠道抢得走"),
        _view(3, "作者丙", "positive", 3, judgment="复购靠促销，会员的信任在变薄", quote="会员的信任在变薄"),
    ]
    thesis = {"title": "复购靠的是信任", "judgment": "会员的信任撑着复购", "disagreement": "作者丙认为复购靠促销"}
    result, = _parsed(views, {**thesis, "sources": _sources(support=[1, 2], oppose=[3])})
    assert (result["for"], result["against"]) == ([1, 2], [3]) and result["disagreement"] == "作者丙认为复购靠促销"
    # 没有人站在另一边，分歧那句不要：反对的那篇编号写错了，或者讲的是别的事。
    result, = _parsed(views, {**thesis, "sources": _sources(support=[1, 2], oppose=[9])})
    assert result["against"] == [] and result["disagreement"] == ""
    # 没标在哪一边的不猜。
    assert _parsed(views, {**thesis, "sources": ["v1", "v2", "v3"]}) == []


def test_theses_need_enough_people_not_an_opponent():
    """看法一致的照样收：两位作者谈到，或者一位作者讲过三篇。12-25 以前一位作者讲的要有人反对才收。"""
    views = [
        _view(1, "作者甲", "positive", 1, judgment="利润几乎都是会员费", quote="利润几乎都是会员费给的"),
        _view(2, "作者甲", "positive", 2, judgment="商品不赚钱，会员费撑着利润", quote="商品上它不打算赚钱"),
        _view(3, "作者甲", "positive", 3, judgment="会员多了，利润跟着会员费往上长", quote="会员数一年比一年多"),
        _view(4, "作者乙", "negative", 4, judgment="会员费占了七成利润", quote="七成利润来自会员费"),
    ]

    def kept(**sides):
        found = _parsed(views, {"title": "会员费撑着利润", "sources": _sources(**sides)})
        return [(one["for"], one["against"]) for one in found]

    assert kept(support=[1, 2]) == kept(support=[1], oppose=[2]) == []
    assert kept(support=[1, 2, 3]) == [([1, 2, 3], [])]
    assert kept(support=[1, 4]) == [([1, 4], [])]


def test_theses_input_leaves_out_risks_and_falsifiers():
    """顺带一句的提醒带上了，模型会拿它当分歧。作者当正题讲的，判断里已经写着。"""
    view = _view(1, "作者甲", "positive", 1, judgment="会员费撑着利润", quote="会员费撑着利润")
    view |= {"risks": ["海外开店不顺"], "falsifiers": ["续费率连着两年往下掉"]}
    text, _used = theses.build_input([view])
    assert "会员费撑着利润" in text and "海外开店不顺" not in text and "续费率" not in text


def test_thesis_validator_rejects_mismatched_judgment_and_single_view():
    """茅台：定价权的判断不能挂在「普通飞天好卖」上；只有一篇的论点丢掉。"""
    views = [
        _view(654, "甲", "positive", 1, judgment="茅台具备逆周期的定价权，淡季也能守住批价",
              quote="逆周期的定价权让淡季批价也稳"),
        _view(1, "乙", "positive", 2, judgment="普通飞天动销很好，终端一直好卖", quote="普通飞天动销很好"),
        _view(2, "丙", "negative", 3, judgment="普通飞天并不好卖，动销在放缓", quote="普通飞天并不好卖"),
        _view(
            487, "丁", "positive", 4,
            judgment="AI 资本开支不影响茅台，分红照旧",
            quote="AI 资本开支不影响茅台",
        ),
    ]
    parsed = _parsed(
        views,
        {"title": "普通飞天好卖", "mechanism": "终端动销强", "sources": _sources(support=[654, 1, 487], oppose=[2])},
        {"title": "逆周期定价权", "mechanism": "淡季也能守住批价", "sources": _sources(support=[654])},
        company="贵州茅台",
    )
    assert len(parsed) == 1
    assert parsed[0]["for"] == [1] and parsed[0]["against"] == [2]
    assert parsed[0]["judgment"] and 654 not in parsed[0]["sources"]
    assert 654 not in parsed[0]["for"] and 487 not in parsed[0]["for"]


def test_thesis_hides_quote_that_does_not_support_the_title():
    views = [
        _view(1, "乙", "positive", 2, judgment="普通飞天动销很好，终端一直好卖",
              quote="逆周期的定价权让淡季批价也稳"),
        _view(2, "丙", "negative", 3, judgment="普通飞天并不好卖，动销在放缓", quote="普通飞天并不好卖"),
    ]
    reply = '{"theses": [{"title": "普通飞天好卖", "mechanism": "终端动销强", "for": ["v1"], "against": ["v2"]}]}'
    parsed = theses.parse_theses(reply, views, company="贵州茅台")
    shown = theses.present({"theses": parsed}, views, "贵州茅台")
    assert shown[0]["quiet_quotes"] == [1]
    masked = theses.mask_unrelated_quotes(views, shown[0])
    assert next(view for view in masked if view["article_id"] == 1)["quote"] == ""
    assert next(view for view in masked if view["article_id"] == 2)["quote"] == "普通飞天并不好卖"


def test_one_view_is_not_attached_to_every_thesis():
    shared = "逆周期定价权让飞天在旺季也能提价，普通飞天动销也好"
    views = [
        _view(654, "甲", "positive", 1, judgment=shared, quote=shared),
        _view(2, "乙", "negative", 2, judgment="逆周期定价权并不稳", quote="逆周期定价权并不稳"),
        _view(3, "丙", "negative", 3, judgment="旺季提价失败了", quote="旺季提价失败了"),
        _view(4, "丁", "negative", 4, judgment="普通飞天动销放缓", quote="普通飞天动销放缓"),
    ]
    reply = (
        '{"theses": ['
        '{"title": "逆周期定价权", "mechanism": "淡季也能守住批价", "for": ["v654"], "against": ["v2"]},'
        '{"title": "旺季提价", "mechanism": "旺季也能提价", "for": ["v654"], "against": ["v3"]},'
        '{"title": "普通飞天动销", "mechanism": "终端动销", "for": ["v654"], "against": ["v4"]}]}'
    )
    parsed = theses.parse_theses(reply, views, company="贵州茅台")
    cited = [ref for thesis in parsed for ref in (*thesis["for"], *thesis["against"], *thesis["mixed"])]
    assert cited.count(654) <= theses.MAX_PER_VIEW
    assert len(parsed) <= 2


def test_a_view_named_in_the_disagreement_stays_under_that_argument():
    """一篇挂了三条论点，要从最不贴的那条拿掉；可是那条的分歧里点了它的名，拿走就只剩一边。"""
    outsourced = "只卖糖浆，瓶子和装瓶都交给外包，自己几乎不占资本"
    views = [
        _view(1, "作者甲", "positive", 1, judgment="往后的增长要靠提价", quote="增长要靠提价"),
        _view(2, "作者乙", "positive", 2, judgment="提价会是增长的主要来源", quote="提价会是增长的主要来源"),
        _view(3, "作者丙", "positive", 3, judgment=outsourced + "，增长也靠喝的人变多", quote="瓶子和装瓶都交给外包"),
        _view(4, "作者甲", "positive", 4, judgment="糖浆利润高，瓶子交给外包", quote="瓶子交给外包"),
        _view(5, "作者乙", "positive", 5, judgment="喝的人变多，卖得就多", quote="喝的人变多，卖得就多"),
    ]
    price = {"title": "增长要靠提价", "judgment": "提价是增长的主要来源",
             "sources": _sources(support=[1, 2], oppose=[3])}
    asset = {"title": "几乎不占资本", "judgment": outsourced, "sources": _sources(support=[3, 4])}
    more = {"title": "喝的人变多", "judgment": "喝的人变多，卖得就多", "sources": _sources(support=[3, 5])}
    named, *others = _parsed(
        views, {**price, "disagreement": "v1 认为增长要靠提价；v3 认为增长靠喝的人变多"}, asset, more)
    assert named["against"] == [3] and named["disagreement"]
    assert [one["for"] for one in others] == [[3, 4], [3, 5]]
    # 没点名的留在更贴的那两条，写着的分歧也就没有人站在另一边。
    plain, *others = _parsed(views, {**price, "disagreement": "有人认为增长不靠提价"}, asset, more)
    assert plain["against"] == [] and plain["disagreement"] == ""
    assert [one["for"] for one in others] == [[3, 4], [3, 5]]


def test_an_article_about_two_things_stays_under_both_arguments():
    """一篇讲到两件事，模型两条都引了，两条底下都列：不照字面看更像哪一条、让另一条拿掉。"""
    both = "铁路和港口都是自己的，成本低；股价这两年涨到位了，现在买不便宜"
    views = [
        _view(1, "作者甲", "positive", 1, judgment="挖煤运煤连成一条线，成本全行业最低", quote="成本全行业最低"),
        _view(2, "作者甲", "positive", 2, judgment="煤价低的时候别家亏，它成本最低还赚钱", quote="它成本最低还赚钱"),
        _view(3, "作者甲", "mixed", 3, judgment=both, quote="股价这两年涨到位了"),
        _view(4, "作者甲", "mixed", 4, judgment="股价涨到位了，等便宜了再买", quote="等便宜了再买"),
        _view(5, "作者甲", "mixed", 5, judgment="现在买不便宜，股息也就四个点", quote="现在买不便宜"),
    ]
    cheap = {"title": "成本全行业最低", "judgment": "铁路港口是自己的，成本最低",
             "sources": _sources(support=[1, 2, 3])}
    price = {"title": "股价已经涨到位", "judgment": "股价这两年涨到位，现在买不便宜",
             "sources": _sources(support=[3, 4, 5])}
    assert [one["for"] for one in _parsed(views, cheap, price)] == [[1, 2, 3], [3, 4, 5]]
    # 前一条另有第四篇撑着，也一样。
    views.append(_view(6, "作者甲", "positive", 6, judgment="自己有铁路，运煤的成本低一截", quote="运煤的成本低一截"))
    cheap["sources"] = _sources(support=[1, 2, 3, 6])
    assert [one["for"] for one in _parsed(views, cheap, price)] == [[1, 2, 3, 6], [3, 4, 5]]


def test_an_argument_with_too_few_left_gives_its_articles_back():
    """一篇最多挂两条论点。三条都靠它撑着，摆不下最后一条；前两条的引用一篇不少。"""
    shared = "会员费撑着利润，自有品牌卖得便宜，开店又很慢"
    views = [
        _view(1, "作者甲", "positive", 1, judgment=shared, quote="会员费撑着利润"),
        _view(2, "作者乙", "positive", 2, judgment="利润几乎都是会员费", quote="利润几乎都是会员费"),
        _view(3, "作者乙", "positive", 3, judgment="自有品牌比大牌便宜两成", quote="比大牌便宜两成"),
        _view(4, "作者乙", "positive", 4, judgment="开店很慢，一年二十几家", quote="一年二十几家"),
    ]
    found = _parsed(
        views,
        {"title": "会员费撑着利润", "sources": _sources(support=[1, 2])},
        {"title": "自有品牌卖得便宜", "sources": _sources(support=[1, 3])},
        {"title": "开店很慢", "sources": _sources(support=[1, 4])},
    )
    assert [(one["title"], one["for"]) for one in found] == [("会员费撑着利润", [1, 2]), ("自有品牌卖得便宜", [1, 3])]


def test_a_repeat_is_left_out_and_the_first_keeps_its_own_words():
    """引用一样的两条只留前一条。后一条的判断、分歧不搬过来：标题讲护城河，下面写的不能是估值。"""
    views = [
        _view(1, "作者甲", "positive", 1, judgment="真房源撑起护城河，可是四十倍市盈率太贵", quote="真房源撑起护城河"),
        _view(2, "作者甲", "mixed", 2, judgment="经纪人网络是护城河，市盈率太贵先不买", quote="经纪人网络是护城河"),
        _view(3, "作者甲", "mixed", 3, judgment="护城河在真房源，市盈率降下来再看", quote="护城河在真房源"),
        _view(4, "作者乙", "positive", 4, judgment="市盈率不贵，现在就是低估", quote="现在就是低估"),
    ]
    moat = {"title": "真房源是护城河", "judgment": "护城河是真房源和经纪人网络", "sources": _sources(support=[1, 2, 3])}
    price = {"title": "市盈率太贵", "judgment": "护城河虽然深，四十倍市盈率还是太贵，要等便宜了再买",
             "disagreement": "v1 认为市盈率太贵；v4 认为现在就是低估",
             "sources": _sources(support=[1, 2, 3], oppose=[4])}
    only, = _parsed(views, moat, price)
    assert (only["judgment"], only["disagreement"]) == ("护城河是真房源和经纪人网络", "")
    assert (only["for"], only["against"]) == ([1, 2, 3], [])


def test_theses_refresh_at_most_daily_when_views_change():
    now = datetime(2026, 10, 20, tzinfo=UTC)
    row = {"views_hash": "old", "prompt_version": theses.PROMPT_VERSION, "created_at": now - timedelta(hours=3)}
    assert not theses.is_stale(row, "old", now=now)
    assert not theses.is_stale(row, "new", now=now)
    assert theses.is_stale({**row, "created_at": now - timedelta(days=2)}, "new", now=now)
    assert theses.is_stale(None, "new", now=now)
    first = [_view(1, "a", "", 1), _view(2, "b", "", 2)]
    assert theses.views_hash(first) == theses.views_hash(list(reversed(first)))
    assert theses.views_hash(first) != theses.views_hash([_view(1, "a", "", 1, judgment="改了")])


def test_settings_have_no_switch_for_theses_from_the_web():
    """公司页自动补论点的开关 11-14 删了：环境里还留着 RESEARCH_THESES_AUTO=1 也不认，不会报错。"""
    from researchlib.config import Settings

    settings = Settings.from_env(
        {
            "DATABASE_URL": "postgresql://research:research@127.0.0.1:5432/research_test",
            "DATA_DIR": "/tmp/research-test-data",
            "PUBLIC_BASE_URL": "https://investment.zldong.com",
            "SOURCES_FILE": "config/sources.yaml",
            "BIND_HOST": "127.0.0.1",
            "BIND_PORT": "8088",
            "RESEARCH_THESES_AUTO": "1",
        }
    )
    assert not hasattr(settings, "theses_auto_enabled")
