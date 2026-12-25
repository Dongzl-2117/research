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
    # 只有链接指回他自己的文章：看不出是他写的还是别人说的，要在那一篇里找得到才算他的（written_before）。
    ("A wet country pays more", "文中引用"),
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


@pytest.mark.parametrize(("before", "label"), [
    # 公司自己说的、交的，写是哪一种，不写登在哪个网站；没有链接的也认得出。
    ("CFO Paul Nelson said on [the earnings call](https://seekingalpha.com/article/1):", "文中引自业绩电话会"),
    ("Nelson put it [this way](https://seekingalpha.com/article/1):", "文中引自业绩电话会"),
    ("From the [Q3 shareholder letter](https://s1.q4cdn.com/2/letter.pdf):", "文中引自致股东的信"),
    ("On the earnings call, Nelson was blunt:", "文中引自业绩电话会"),
    ("Umbrellas are seasonal. The company opens its S-1 like this:", "文中引自招股书"),
    # 新闻稿登在公司自己的网站上，写网址看得出是哪家；登在放文件的地方，写新闻稿；别的文件不写放在哪。
    ("From [the press release](https://news.wellies.example/1):", "文中引自 news.wellies.example"),
    ("From [the press release](https://d1.cloudfront.net/1.pdf):", "文中引自新闻稿"),
    ("From [the ruling](https://www.courtlistener.com/1.pdf):", "文中引用"),
    # 常引的报纸写平常的叫法，不管链接上写的是人名、文章名还是带不带 The。
    ("[Mary Nelson](https://www.wired.com/rain) has a theory:", "文中引自 Wired"),
    ("From [The Wall Street Journal](https://archive.org/1):", "文中引自 Wall Street Journal"),
    # 图片不是出处。
    ("![A chart](https://charts.example/1.png) shows it all:", "文中引用"),
    # 看不出指到哪里的链接，照上面的字认，不写中转的那个网站。
    ("From [the New York Times](https://rainletter.passport.online/c/1):", "文中引自 New York Times"),
    ("From [Puddle Weekly](https://rainletter.passport.online/c/2):", "文中引自 Puddle Weekly"),
    ("[This piece](https://rainletter.passport.online/c/3) explains it:", "文中引用"),
    # 「I wrote」是他自己的；在说话的换成了别人的不是。
    ("Go back to what I wrote [in 2025](https://rainletter.com/2025/rain/) about umbrellas:", ""),
    ("I’ve already explained this in a post that argued against umbrellas, and concluded:", ""),
    ("As I noted, prices are rising; Mary Nelson explained:", "文中引用"),
    ("As I noted last week, Mary Nelson said:", "文中引用"),
    ("I asked Mary Nelson about this:", "文中引用"),
    ("The piece I linked above noted:", "文中引用"),
    # 他写过这件事，这一段是不是他写的看不出。
    ("I wrote about umbrellas last year.", "文中引用"),
])
def test_the_line_before_a_quote_says_whose_it_is(before, label):
    assert cited.source_of(before, "rainletter") == label


def test_his_own_words_leave_out_what_only_looks_like_his():
    body = """Rain is good for shops.

The paper reports on [umbrellas](https://www.morning-umbrella.com/1):

> Umbrella makers
> sold half as many units, and
> nobody
> knows why.

[Umbrella makers](https://www.morning-umbrella.com/2) sold half as many units, and *nobody* knows why.

I know why. Mary Nelson said “people simply stay at home whenever it rains” and left.

Her partner was blunt:

We gave up on umbrellas.

There are two reasons:

- People stay at home. The library put it best: Nobody has ever sold an umbrella on a dry day in this town. I agree.

People stay at home. The library put it best:

> Nobody has ever sold an umbrella on a dry day in this town.

I agree.

- Umbrellas get lost.

**The lesson:** close shops when it rains."""
    assert cited.own_words(body).split("\n") == [
        "Rain is good for shops.",
        "The paper reports on [umbrellas](https://www.morning-umbrella.com/1):",
        "I know why. Mary Nelson said  and left.",
        "Her partner was blunt:",
        "There are two reasons:",
        "- People stay at home. The library put it best: I agree.",
        "People stay at home. The library put it best:",
        "I agree.",
        "- Umbrellas get lost.",
        "**The lesson:** close shops when it rains.",
    ]


def test_quoted_blocks_come_with_the_paragraph_before_them():
    assert cited.blocks("A:\n\n> one\n>\n> two\n\nB\n\n> three") == [("> one\n>\n> two", "A:"), ("> three", "B")]
    assert cited.blocks("没有引用") == cited.blocks("") == []
