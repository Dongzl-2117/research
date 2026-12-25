"""重排的小模型：切词、读得快不快、读不了怎么办。用的就是仓库里那一份模型。"""

import threading
import time

import pytest

from researchlib import rerank
from researchlib.config import existing_or_repo

ASKED = "仓储会员店为什么赚钱"
ANSWER = (
    "《随手记》\n仓储会员店不靠货价赚钱。货按接近成本的价钱卖，利润几乎全在会员费里，便宜又让人愿意续费，店越滚越大。")
REPEATS = "《随手记》\n仓储会员店为什么赚钱？这个问题问了好几个人，都说不清楚，仓储会员店门口的人倒是越来越多。"
ASIDE = "《随手记》\n周末带孩子去爬山，路上堵了两个小时，山顶风很大，下山吃了一碗面。"


@pytest.fixture(scope="module")
def reader():
    return rerank.Reader(existing_or_repo(rerank.FOLDER))


@pytest.fixture(autouse=True)
def _in_no_hurry(monkeypatch):
    """机器再慢也等它读完：这里看的是算得对不对。"""
    monkeypatch.setattr(rerank, "DEADLINE_S", 60)


def test_the_pieces_with_the_smallest_numbers_are_joined_first():
    """编号小的先并，一样大的先并左边的；词表里没有的字按字节写，换行自成一个词，前后各自从头切。"""
    vocabulary = [
        "<pad>", "<eos>", "<bos>", "<unk>", *(f"<0x{value:02X}>" for value in range(256)),
        "\n", "甲乙", "乙丙", "▁甲乙", "丙丁", "▁", "甲", "乙", "丙", "丁",
    ]
    tokens = rerank.Tokens(vocabulary)

    def cut(text):
        return [vocabulary[number] for number in tokens.encode(text)]

    assert cut("甲乙丙丁") == ["▁甲乙", "丙丁"]  # 甲乙先并，乙丙就并不成了
    assert cut("乙丙丁") == ["▁", "乙丙", "丁"]
    assert cut("甲乙\n甲 丙丁") == ["▁甲乙", "\n", "▁", "甲", "▁", "丙丁"]
    assert cut("戊") == ["▁", "<0xE6>", "<0x88>", "<0x8A>"]
    assert cut("") == []


def test_the_shipped_words_cut_text_the_way_the_model_was_taught(reader):
    """留下来的词表里，常用字、标点、换行都在；切出来拼回去还是原文。"""
    names = {number: word for word, number in reader._tokens.rank.items()}
    for text in (ANSWER, REPEATS, "Costco 的会员费，2024 年 48.3 亿美元。\n\n为什么能涨价？"):
        words = [names[number] for number in reader._tokens.encode(text)]
        assert "".join(words).replace("▁", " ").replace("\n ", "\n").strip() == text
    assert len(reader._tokens.encode("仓储会员店")) <= 5


def test_an_answer_scores_above_a_passage_that_repeats_the_question(reader):
    answer, repeats, aside = reader(ASKED, [ANSWER, REPEATS, ASIDE])()
    assert answer > repeats > aside and answer - aside > 3
    # 哪种处理器上都算出这几个分。换一份教过的模型，这一行跟着换。
    assert [answer, repeats, aside] == pytest.approx([4.9, 2.6, -9.2], abs=0.2)


def test_a_mark_does_not_depend_on_what_else_is_on_the_page(reader):
    """同一段和谁一起交过来，分一点不差：以前两段两段地读，换个邻居分就变，分差不多的几段先后跟着换。"""
    alone = reader(ASKED, [ANSWER])()
    reader._known.clear()
    assert reader(ASKED, [ANSWER + ASIDE * 5, REPEATS, ANSWER])()[2:] == alone


def test_a_long_passage_is_read_up_to_the_limit(reader):
    marks = reader(ASKED, ["《随手记》\n" + "会员费。" * 5000, ""])()
    assert len(marks) == 2 and all(isinstance(mark, float) for mark in marks)


def test_what_was_read_before_is_not_read_again(reader, monkeypatch):
    first = reader(ASKED, [ANSWER, ASIDE])()

    def again(_ids):
        raise AssertionError("又读了一遍")

    monkeypatch.setattr(reader, "_read", again)
    assert reader(ASKED, [ASIDE, ANSWER])() == first[::-1]


def test_what_is_being_read_is_waited_for(reader, monkeypatch):
    """检索页还没查完就先叫它读，用的时候再来要一遍：等正在读的那一份，不另读。排着队被别人放弃了的那几段，这次没有分，
    读完的照样给，下次重读。"""
    released, read = threading.Event(), []
    monkeypatch.setattr(reader, "_read", lambda ids: read.append(ids) or released.wait(5) and float(len(ids)))
    texts = [f"第 {n} 段" for n in range(rerank.WORKERS + 1)]
    ahead = reader("先读起来", texts)
    again = reader("先读起来", texts[::-1])
    released.set()
    assert again() == ahead()[::-1] and len(read) == len(texts)

    released.clear()
    first, second = reader("换一个问题", texts, 0), reader("换一个问题", texts)
    at_once = reader._pool._max_workers
    while len(read) < len(texts) + at_once:
        time.sleep(0.01)
    assert first() is None
    released.set()
    assert second().count(None) == len(texts) - at_once
    assert None not in reader("换一个问题", texts)()


def test_too_slow_or_broken_means_no_marks(reader, monkeypatch):
    """机器正忙、读到一半出错：都不给分，搜索照原来的先后，不报错、不久等。"""
    released = threading.Event()
    monkeypatch.setattr(rerank, "DEADLINE_S", 0.05)
    monkeypatch.setattr(reader, "_read", lambda ids: released.wait(5) and 0.0)
    rerank.use_scorer(reader)
    assert rerank.begin("机器正忙的时候问的", [ANSWER])() is None
    released.set()

    def broken(_ids):
        raise RuntimeError("读到一半坏了")

    monkeypatch.setattr(reader, "_read", broken)
    assert rerank.begin("读到一半坏了的时候问的", [ANSWER])() is None
    assert rerank.begin("没有段落", [])() is None


def test_a_missing_model_is_tried_once_and_search_goes_on(monkeypatch, tmp_path):
    tried = []
    monkeypatch.setattr(rerank, "existing_or_repo", lambda name: tried.append(name) or tmp_path / "没有")
    monkeypatch.setattr(rerank, "_state", rerank._State())
    assert rerank.begin(ASKED, [ANSWER])() is None and rerank.begin(ASKED, [ANSWER])() is None
    assert len(tried) == 1


def test_a_machine_that_gets_the_marks_wrong_goes_without(monkeypatch, caplog):
    """12-24 合进去的那份，在没有 VNNI 指令的 x86 机器上给答得上的 13.6 分、不相干的 11.7 分。"""
    marks = iter([13.6, 11.7])
    monkeypatch.setattr(rerank.Reader, "_read", lambda self, ids: next(marks))
    monkeypatch.setattr(rerank, "_state", rerank._State())
    assert rerank.begin(ASKED, [ANSWER])() is None
    assert "算不对" in caplog.text
