from researchlib.linked_videos import keys_in, paragraphs


def test_keys_in_order_without_repeats():
    text = "[视频号](https://weixin.qq.com/sph/AbC_12-3) https://weixin.qq.com/sph/Zzzz9 https://weixin.qq.com/sph/AbC_12-3"
    assert keys_in(None, text) == ["AbC_12-3", "Zzzz9"]


def test_trailing_tags_are_dropped_but_not_tags_inside():
    assert paragraphs("讲 #可乐 的一段\n\n第二段 #美股#标普 #投资 @李四 ") == ["讲 #可乐 的一段", "第二段"]
    assert paragraphs("#全是 #话题") == []
    assert paragraphs("") == []
