"""重排前后不靠小模型的几步：先读哪几段，讲没讲机制、写在什么时候、是不是别人在说各折成几分。"""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from researchlib import rerank, retrieval
from researchlib.retrieval import Fragment, Passage, Query, Term, _as_asked, _reread, _unread
from researchlib.web.queries import Scope

NOW = datetime.now(UTC)


def one(number: int, *, told: int | None = 1, source: str = "shop-a", days: int = 30, **more) -> Fragment:
    borrowed = more.pop("borrowed", False)
    peak = Passage(number, 0, "", f"第{number}段", f"第{number}篇", source, NOW - timedelta(days=days),
                   score=100.0 - number, mechanism=told, **more)
    return Fragment(number, peak.title, source, peak.published_at, "", "", peak, [peak], peak.score, False,
                    borrowed=borrowed)


def asked(*, years=(), recent=False) -> Query:
    return Query(
        raw="仓储会员店为什么赚钱", terms=[], companies=[], authors=[], excludes=[], pairs=[], years=list(years),
        recent=recent, overview=False, timeline=False, author_intent=False)


@pytest.fixture()
def reader():
    """假的小模型：marks 里写了几分就是几分，别的 0 分。read 是它读到的第几篇，按读的次序。"""
    class Reader:
        marks: dict[int, float] = {}
        read: list[int] = []

        def __call__(self, _question, passages):
            self.read = [int(text.split("第")[1].split("篇")[0]) for text in passages]
            marks = [self.marks.get(number, 0.0) for number in self.read]
            return lambda: marks

    it = Reader()
    rerank.use_scorer(it)
    return it


def order(fragments, query=None, business=1.0):
    out, _read = _reread("问", query or asked(), fragments, frozenset({"filings"}), business)()
    return [fragment.article_id for fragment in out]


def test_time_is_spent_on_passages_that_explain_the_business(reader, monkeypatch):
    """只读得完两段：排第五、讲透了生意的先读，排第一、没在讲生意的不读。"""
    monkeypatch.setattr(retrieval, "REREAD", 2)
    monkeypatch.setattr(retrieval, "REREAD_TOP", 0)
    listed = [one(1, told=0), one(2, told=0), one(3), one(4, told=0), one(5, told=2)]
    assert order(listed) == [5, 3, 1, 2, 4]
    assert sorted(reader.read) == [3, 5]


def test_the_first_few_are_always_read(reader, monkeypatch):
    """问一个数的，写着答案的那段排第一、没在讲生意：照样读，读到答案就还在最前面。"""
    monkeypatch.setattr(retrieval, "REREAD", 3)
    monkeypatch.setattr(retrieval, "REREAD_TOP", 1)
    reader.marks = {1: 5.0}
    listed = [one(1, told=0), *(one(number, told=2) for number in range(2, 7))]
    assert order(listed)[0] == 1
    assert len(reader.read) == 3 and 1 in reader.read


def test_filings_are_not_read_and_keep_their_place(reader):
    reader.marks = {3: 2.0}
    listed = [one(1), one(2, source="filings"), one(3)]
    assert order(listed) == [3, 2, 1]
    assert 2 not in reader.read


def test_a_question_not_about_business_is_judged_by_the_answer_alone(reader):
    """「什么时候该卖」答得最好的本来就没在讲哪门生意，不因为这个往后排。"""
    reader.marks = {1: 1.0}
    listed = [one(1, told=0), one(2, told=2)]
    assert order(listed, business=0.0) == [1, 2]
    assert order(listed, business=1.0) == [2, 1]


def test_asked_about_now_the_newer_of_two_equal_answers_comes_first(reader):
    listed = [one(1, days=1500), one(2, days=10)]
    assert order(listed) == [1, 2]
    assert order(listed, asked(recent=True)) == [2, 1]


def test_asked_about_a_year_what_was_written_that_year_comes_first(reader):
    listed = [one(1, days=0), one(2, days=800)]
    then = (NOW - timedelta(days=800)).year
    assert order(listed, asked(years=[then])) == [2, 1]


def test_what_someone_else_said_counts_for_less(reader):
    listed = [one(1, borrowed=True), one(2)]
    assert order(listed) == [2, 1]


def test_the_person_asked_about_speaking_is_not_held_back_for_talking_of_no_business():
    silent, speaking = one(1, told=0), one(2, told=0, voiced=True)
    assert _unread(asked(), silent, 1.0) < _unread(asked(), speaking, 1.0) == 0.0


@pytest.mark.parametrize(("typed", "author", "left"), [
    # 只问一家公司，和只搜公司名一样，问它的商业模式。人名是作者（范围收到他名下）、是写到的人，都一样。
    ("王小明怎么看沃尔玛", "王小明", "沃尔玛 商业模式 怎么赚钱"),
    ("段永平怎么看沃尔玛", "", "沃尔玛 商业模式 怎么赚钱"),
    ("段永平对Walmart的看法是什么", "", "对Walmart 商业模式 怎么赚钱"),
    # 还写了别的，问的是那件事。
    ("王小明怎么看沃尔玛的毛利", "王小明", "沃尔玛的毛利"),
    ("巴菲特怎么评价会员制", "", "会员制"),
    # 问的是办法，或者没说是谁的看法：一个字不动。
    ("怎么看一家公司有没有定价权", "", "怎么看一家公司有没有定价权"),
    ("王小明怎么看出沃尔玛能赢", "王小明", "怎么看出沃尔玛能赢"),
    ("段永平为什么不买沃尔玛", "", "段永平为什么不买沃尔玛"),
])
def test_asked_what_someone_thinks_the_model_reads_only_what_it_is_about(typed, author, left):
    query = replace(asked(), raw=typed, authors=[author] if author else [], terms=[
        Term("沃尔玛", "company", 0, forms=["沃尔玛", "Walmart"], company_id=1)] if "会员" not in typed else [],
        companies=[{"id": 1}] if "会员" not in typed else [])
    everything = Scope(source_ids=["shop-a", "shop-b"])
    assert _as_asked(query, everything, replace(everything, source_ids=["shop-a"]) if author else everything) == left
