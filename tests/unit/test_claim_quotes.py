"""分歧里写着「某某认为……」，挑他正好在说这件事的那一句。句子都是编的。"""

from researchlib import claim_quotes as cq
from researchlib import quote_chinese as qc


def test_each_article_named_in_a_disagreement_has_its_own_claim():
    text = "v12（王小明）、v15 认为雨伞会涨价，因为布料贵；v18（李四）也认为雨伞会涨价，但是因为雨水多，v20 认为不会。"
    assert cq.claims(text) == {
        12: "雨伞会涨价，因为布料贵", 15: "雨伞会涨价，因为布料贵", 18: "雨伞会涨价，但是因为雨水多", 20: "不会"}
    assert cq.claims("两边说的不是一回事") == cq.claims("") == cq.claims(None) == {}


def test_sentences_are_read_alone_and_with_the_next_one():
    pairs = [("I disagree.", "我不这么看。"), ("Rain sells umbrellas.", "下雨才卖得动伞。"), ("x" * 90, "长" * 90)]
    assert cq._windows(pairs) == [
        ("I disagree.", "我不这么看。"),
        ("I disagree. Rain sells umbrellas.", "我不这么看。下雨才卖得动伞。"),
        ("Rain sells umbrellas.", "下雨才卖得动伞。"),
        ("Rain sells umbrellas. " + "x" * 90, "下雨才卖得动伞。" + "长" * 90),
        ("x" * 90, "长" * 90),
    ]
    assert cq._windows([("我不这么看。", ""), ("下雨才卖得动伞。", "")])[1] == ("我不这么看。下雨才卖得动伞。", "")
    # 合起来太长的不并。
    assert len(cq._windows([("长" * 60, ""), ("长" * 60, "")])) == 2


def test_what_is_mostly_inside_quotation_marks_is_someone_elses():
    assert cq._others("公司回应说：“我们的雨伞从来不涨价，以后也不会涨。”")
    assert not cq._others("所谓“雨伞自由”，说到底是布料便宜了，跟下不下雨没关系。")


def _marks(**given):
    """假的小模型：句子里有哪个词，就给哪个分。"""
    def read(_claim, texts):
        return [next((mark for word, mark in given.items() if word in text), -4.0) for text in texts]
    return read


def test_a_closer_sentence_replaces_the_quote_shown_now():
    texts = ("天气不好。", "我不这么看。布料贵了，雨伞要涨价。", "布料贵了，雨伞要涨价。", "雨伞好卖。")
    found = [(text, "") for text in texts]
    read = _marks(不这么看=5.6, 布料=5.0, 好卖=5.2, 广告=1.0)
    # 最像的是挨着的两句，其中一句自己就够了：只摆那一句。另外一句短的，说的是别的事。
    assert cq.closer("雨伞会涨价", "广告做得好", found, read) == ("布料贵了，雨伞要涨价。", "")
    # 现在没有原话可摆的，也能挑。
    assert cq.closer("雨伞会涨价", "", found, read) == ("布料贵了，雨伞要涨价。", "")
    # 原来那句已经在说这件事，或者挑出来的没有明显更像，不换。
    assert cq.closer("雨伞会涨价", "广告说雨伞涨价", found, _marks(布料=9.0, 广告=4.6)) is None
    assert cq.closer("雨伞会涨价", "广告做得好", found, _marks(布料=3.0, 广告=1.8)) is None
    assert cq.closer("雨伞会涨价", "广告做得好", found, _marks(布料=1.9, 广告=-3.0)) is None
    # 小模型读不了、没有句子可挑的，照旧。
    assert cq.closer("雨伞会涨价", "广告做得好", found, lambda _claim, _texts: None) is None
    assert cq.closer("雨伞会涨价", "广告做得好", [], read) is None


def test_the_chinese_is_what_the_small_model_reads():
    found = [("Cloth got dearer, so umbrellas will too.", "布料贵了，雨伞也会涨价。")]
    assert cq.closer("雨伞会涨价", "", found, _marks(布料=5.0)) == found[0]


def test_one_paragraph_of_a_translation_pairs_up_sentence_by_sentence():
    source = "<p>Cloth got dearer.<sup><a href='#1'>1</a></sup> Umbrellas will follow. Rain does not matter.</p>"
    target = "<p>布料贵了。<sup><a href='#1'>1</a></sup>雨伞会跟着涨。下不下雨不要紧。</p>"
    assert qc.sentence_pairs(source, target) == [
        ("Cloth got dearer.", "布料贵了。"), ("Umbrellas will follow.", "雨伞会跟着涨。"),
        ("Rain does not matter.", "下不下雨不要紧。")]
    # 没译出来、还放着英文的那一段不要。
    assert qc.sentence_pairs(source, source) == []


def test_articles_no_one_argues_with_are_read_against_the_argument_itself():
    thesis = {"title": "雨伞会涨价", "judgment": "布料贵了，雨伞会涨价",
              "disagreement": "v12（王小明）认为雨伞会涨价，因为布料贵；v18 认为不会",
              "for": [12, 15, 16], "against": [18, 19], "mixed": [20]}
    # 点了名的各照各的话比；没点名的只挑认同的。底下已经摆够了的，只看摆着的那几篇。
    named = [(12, "雨伞会涨价，因为布料贵", True), (18, "不会", True)]
    judged = [(15, "布料贵了，雨伞会涨价", False), (16, "布料贵了，雨伞会涨价", False)]
    assert cq._asked(thesis, {12, 15}) == named + judged
    assert cq._asked(thesis, {12, 15, 18, 19}) == named + judged[:1]
    assert cq._asked({"title": "雨伞会涨价", "for": [15]}, set()) == [(15, "雨伞会涨价", False)]


def test_sentences_picked_before_an_update_stay_unless_the_claim_changed():
    before = {"for": [12, 15], "against": [18], "disagreement": "v12 认为会涨价；v18 认为不会"}
    after = {"for": [12, 15, 16], "against": [18], "disagreement": "v12 认为会涨价；v18 认为明年才会"}
    assert cq._held(after, before) == {12, 15}  # 16 是新引进来的，18 的说法变了
    assert cq._held(after, {}) == set()


def test_numbers_and_dots_of_a_list_are_left_off():
    for mark in ("3、", "• ", "，", "（1）", "2. ", "（"):
        assert cq._bare(mark + "布料贵了，雨伞会涨价") == "布料贵了，雨伞会涨价"
    assert cq._bare("雨伞会涨价，是布料贵了（布料不是雨伞，是原料") == "雨伞会涨价，是布料贵了"
    # 数字本身不动，有头有尾的括号也不动。
    for text in ("3.5 米的布", "2026 年布料贵了", "12 米的布", "（王小明）布料贵了", "布料贵了（约两成）"):
        assert cq._bare(text) == text


def test_a_stricter_mark_can_be_asked_for():
    found = [("布料贵了，雨伞要涨价。", "")]
    assert cq.closer("雨伞会涨价", "", found, _marks(布料=4.0)) == found[0]
    assert cq.closer("雨伞会涨价", "", found, _marks(布料=4.0), least=cq.SAYS) is None


def test_a_busy_machine_is_asked_twice(monkeypatch):
    """有一句没读完就再读一次，还不行这一条先不换，等下一晚。"""
    turns = [[1.0, None], [1.0, 2.0], [3.0, None], None]
    monkeypatch.setattr(cq.rerank, "begin", lambda _claim, _part: lambda: turns.pop(0))
    assert cq._read("开市客靠会员费赚钱。", ["甲", "乙"]) == [1.0, 2.0]
    assert cq._read("开市客靠会员费赚钱。", ["甲", "乙"]) is None and not turns


def test_a_sentence_already_shown_is_recognised_in_another_article():
    shown = ["王小明说过：好公司的生意要简单，看得懂，赚得到真钱。",
             "The best business is one that needs very little capital to grow."]
    assert cq._again("好公司的生意要简单，看得懂，赚得到真钱，这样才拿得住。", shown)
    assert cq._again("生意要简单", shown)
    assert not cq._again("好公司的生意不一定好懂，要多看几年。", shown)
    assert cq._again("He added: “The best business is one that needs very little capital to grow.”", shown)
    # 英文里几个词碰巧一样不算。
    assert not cq._again("The best business is one with a brand people love.", shown)
