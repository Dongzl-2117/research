"""作者的「原话」是不是他在文章里引来的、引自哪里。句子和报纸都是编的。"""

import pytest

from researchlib import cited

BODY = """The umbrella business is in trouble. From the [Morning Umbrella](https://www.morning-umbrella.com/2026/rain):

> Umbrella makers sold half as many units as analysts expected.
>
> Shares fell by a tenth.

That is not the whole story. Mary Nelson [explains the real problem](https://blog.dryfeet.net/2026/why):

> People simply stay at home when it rains.

I wrote in [Umbrellas and Rain](https://rainletter.com/2025/umbrellas-and-rain/):

> An umbrella is a service, not a product.

In last week’s [Daily Drizzle’s](https://drizzle.example/1) report:

> Umbrellas get lost, not worn out.

On his weblog, [On his weblog](https://weblog.wellies.net/2) that is:

> Boots outsell umbrellas.

From [an interview with Mary Nelson](https://rainletter.com/2025/an-interview-with-mary-nelson/):

> We never raised the price of an umbrella.

As I noted at the time:

> Rain is a distribution channel.

The [Morning Umbrella](https://www.morning-umbrella.com/2026/rain) counted shops. The report went on:

> Nobody buys a second umbrella.

Mary Nelson argued in [The Umbrella Paradox](https://www.rainlaw.org/note/1):

> Shops that sell rain gear pray for rain.

[From Morning Umbrella](https://www.morning-umbrella.com/2026/sun), a week later:

> The sun came out.

I agree with [Mary Nelson’s take](https://blog.dryfeet.net/2026/film) on the [film](https://videos.example/3) about it:

> The film is an advertisement.

Another way to put it, says a post [M.G. Nelson dubs “The Wet Year”](https://500umbrellas.com/wet):

> Everybody is a weatherman now.

In 2025 I called it [the umbrella tax](../2025/the-umbrella-tax.md):

> A wet country pays more for its shoes.

A reader writes with regards to my [note on shoes](../2025/the-umbrella-tax.md):

> Dry countries pay for sunglasses.

Paul Nelson [wrote about this](https://letters.example/9) in response to my piece, [Umbrellas and Rain](https://rainletter.com/2025/umbrellas-and-rain/):

> Nobody rents an umbrella twice.

I still think umbrellas are cheap.
"""


@pytest.mark.parametrize(("quote", "label"), [
    ("Umbrella makers sold half as many units", "文中引自 Morning Umbrella"),
    ("Shares fell by a tenth.", "文中引自 Morning Umbrella"),
    ("Umbrellas get lost", "文中引自 Daily Drizzle"),
    # 链接上的字不是名字的，写网站。
    ("People simply stay at home", "文中引自 blog.dryfeet.net"),
    ("Boots outsell umbrellas", "文中引自 weblog.wellies.net"),
    # 引自己以前写的，还是他的话；引他登过的采访，是受访的人说的。
    ("An umbrella is a service", ""),
    ("We never raised the price", "文中引用"),
    ("Rain is a distribution channel", ""),
    ("A wet country pays more", ""),
    # 看不出是谁的，不编名字：整段前面那个链接说的是别的事。
    ("Nobody buys a second umbrella", "文中引用"),
    # 链接上是那篇文章的名字。
    ("Shops that sell rain gear", "文中引自《The Umbrella Paradox》"),
    ("The sun came out.", "文中引自 Morning Umbrella"),
    # 一句里几个链接：说的是「谁的看法」的那个；人名里的点不是句号。
    ("The film is an advertisement", "文中引自 blog.dryfeet.net"),
    ("Everybody is a weatherman now", "文中引自 500umbrellas.com"),
    # 链接指着他的文章，话是别人写来的。
    ("Dry countries pay for sunglasses", "文中引用"),
    ("Nobody rents an umbrella twice", "文中引自 letters.example"),
    # 正文里他自己写的，和太短的，不算引用。
    ("umbrellas are cheap", None),
    ("rain", None),
])
def test_a_quoted_passage_says_where_it_comes_from(quote, label):
    assert cited.credit(quote, BODY, "rainletter") == label


def test_quoted_blocks_come_with_the_paragraph_before_them():
    assert cited.blocks("A:\n\n> one\n>\n> two\n\nB\n\n> three") == [("> one\n>\n> two", "A:"), ("> three", "B")]
    assert cited.blocks("没有引用") == cited.blocks("") == []
