"""保住全文：改稿、删稿的判断和版本对比；外链图片的地址抽取、只连公网、下载后的显示；图片文字块。"""

import socket
import urllib.request

import pytest

from researchlib import remote_images
from researchlib.chunks import OCR_MIN_CHARS, ocr_chunks
from researchlib.ocr_units import normalize_units
from researchlib.remote_images import (
    FetchError,
    _check_host,
    _checked_create_connection,
    _Redirects,
    blocked_address,
    check_address,
    download,
    external_urls,
    image_extension,
    photon_origin,
    proxy_fake_ip,
)
from researchlib.render import image_anchor, img_tag_url, normalize_image_url, render_body
from researchlib.revisions import _real_edits, article_text, diff_blocks, judge_replacement, label

LONG = "腾讯的广告加载率还在提升，视频号是新的广告库存。" * 30


def _png(fmt: str = "PNG", size: tuple[int, int] = (2, 2)) -> bytes:
    import io

    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(out, fmt)
    return out.getvalue()


def test_deleted_notice_and_heavy_shrink_are_held():
    assert judge_replacement(LONG, "该内容已被发布者删除") == "deleted"
    assert judge_replacement(LONG, "此内容因违规无法查看\n\n点击查看更多") == "deleted"
    assert judge_replacement(LONG, LONG[: len(LONG) // 3]) == "shrunk"
    # 正常改稿、加了几句、短帖之间的改动都照常替换。
    assert judge_replacement(LONG, LONG + "补充一句。") == ""
    assert judge_replacement(LONG, LONG[: int(len(LONG) * 0.8)]) == ""
    assert judge_replacement("短帖。", "改过的短帖。") == ""
    # 很长的正文里引用了「已被删除」的字样不算删稿。
    assert judge_replacement(LONG, LONG + "原文说该内容已被发布者删除，我们存了一份。") == ""


def test_diff_blocks_keep_context_and_mark_changes():
    old = "\n".join(f"第 {index} 段没变。" for index in range(8)) + "\n原来的结论：看好。"
    new = "\n".join(f"第 {index} 段没变。" for index in range(8)) + "\n改后的结论：看淡。"
    blocks = diff_blocks(old, new)
    kinds = [block["kind"] for block in blocks]
    assert kinds[-2:] == ["del", "add"]
    assert blocks[-2]["text"] == "原来的结论：看好。" and blocks[-1]["text"] == "改后的结论：看淡。"
    assert "skip" in kinds and kinds.count("same") <= 2


def test_revision_label_prefers_held_versions():
    assert label(None) == ""
    assert label({"previous": 2, "held": ""}) == "改过"
    assert label({"previous": 1, "held": "deleted"}) == "后续版本已删除"
    assert label({"previous": 0, "held": "shrunk"}) == "后续版本内容缺失"


ZSXQ_POST = """# 腾讯的广告库存

- 作者：方伟Rey
- 时间：2026-10-23 10:20 (UTC+8)
- 类型：talk
- 点赞 {likes} · 评论 1 · 阅读人数 {reads}

腾讯的广告加载率还在提升，视频号是新的广告库存。
{comments}"""


def test_like_and_read_counts_are_not_an_edit():
    """星球归档头里的点赞、阅读数每次抓都会变，评论回复也会多，这些都不是作者改稿。"""
    before = ZSXQ_POST.format(likes=3, reads=210, comments="")
    after = ZSXQ_POST.format(likes=7, reads=616, comments="\n## 评论里的回复\n\n作者补充：视频号还在涨。\n")
    assert article_text(before) == article_text(after)
    assert article_text(before) == "#腾讯的广告库存腾讯的广告加载率还在提升，视频号是新的广告库存。"
    edited = before.replace("还在提升", "开始见顶")
    assert article_text(edited) != article_text(before)
    # 旧版从旧到新：只有和下一版正文不一样的才算改过。
    rows = [{"id": 1, "body_md": before}, {"id": 2, "body_md": after}, {"id": 3, "body_md": before}]
    assert [row["id"] for row in _real_edits(rows, edited)] == [3]
    assert _real_edits(rows[:2], after) == []


def test_external_urls_cover_markdown_html_and_lazy_images():
    body = (
        '![图](https://mmbiz.qpic.cn/a.png "标题")\n'
        '<p><img class="rich" data-src="https://mmbiz.qpic.cn/b.jpeg?wx_fmt=jpeg&amp;tp=webp" '
        'src="data:image/svg+xml,xx"></p>\n'
        "<img src='//img.example.com/c.gif'>\n"
        "![本地](images/d.png)\n"
        "![重复](https://mmbiz.qpic.cn/a.png)"
    )
    assert external_urls(body) == [
        "https://mmbiz.qpic.cn/a.png",
        "https://mmbiz.qpic.cn/b.jpeg?wx_fmt=jpeg&tp=webp",
        "https://img.example.com/c.gif",
    ]
    assert img_tag_url('<img src="x.png" data-src="y.png">') == "y.png"
    assert normalize_image_url("ftp://x/y.png") == ""


def test_downloaded_external_images_render_locally_with_anchor():
    digest = "ab" * 32
    mapping = {"https://mmbiz.qpic.cn/a.png": f"/media/remote/ab/{digest}.png"}
    markdown = str(render_body("![图](https://mmbiz.qpic.cn/a.png)\n\n![](https://other.example/b.png)", mapping))
    assert f'src="/media/remote/ab/{digest}.png"' in markdown and f'id="{image_anchor(digest)}"' in markdown
    assert "外部图片已省略" in markdown and "other.example" not in markdown
    html = str(render_body('<p><img data-src="https://mmbiz.qpic.cn/a.png" src="data:x"></p>', mapping, "html"))
    assert f'src="/media/remote/ab/{digest}.png"' in html


def test_downloads_only_reach_public_addresses():
    for address in ("10.1.2.3", "127.0.0.1", "192.168.1.1", "169.254.169.254", "100.101.102.103", "::1",
                    "::ffff:127.0.0.1", "fe80::1%eth0", "224.0.0.1", "0.0.0.0", "不是地址"):
        assert blocked_address(address), address
    assert not blocked_address("1.1.1.1") and not blocked_address("2606:4700:4700::1111")
    with pytest.raises(FetchError):
        download("file:///etc/passwd")
    with pytest.raises(FetchError):
        download("http://127.0.0.1:5432/a.png")
    # 跳转到 http(s) 以外的地址不跟。
    request = urllib.request.Request("https://mmbiz.qpic.cn/a.png")
    with pytest.raises(FetchError):
        _Redirects().redirect_request(request, None, 302, "Found", {}, "file:///etc/passwd")


def test_wordpress_cdn_images_come_from_the_origin_first(monkeypatch):
    """Stratechery 的图在 i0.wp.com 上，CDN 对一部分图回 404：先下原站那一张（去掉缩放参数），
    下不来再试 CDN，两边的原因都记下。（两边在 Mac mini 上都解析到代理假地址，见下一条。）"""
    cdn = "https://i0.wp.com/stratechery.com/wp-content/uploads/2024/05/chart.png?resize=640%2C470&ssl=1"
    origin = "https://stratechery.com/wp-content/uploads/2024/05/chart.png"
    assert photon_origin(cdn) == origin
    assert photon_origin("https://i3.wp.com/example.com/a/b.jpg") == "https://example.com/a/b.jpg"
    for other in ("https://i0.wp.com/a.png", origin, "https://mmbiz.qpic.cn/a.png", "https://i9.wp.com/x.com/a.png"):
        assert photon_origin(other) == "", other
    calls: list[str] = []
    broken: dict[str, str] = {}

    def fake(url):
        calls.append(url)
        if url in broken:
            raise FetchError(broken[url])
        return _png(), "image/png"

    monkeypatch.setattr(remote_images, "_download", fake)
    assert download(cdn)[1] == "image/png" and calls == [origin]
    calls.clear()
    broken[origin] = "HTTP 404"
    assert download(cdn)[1] == "image/png" and calls == [origin, cdn]
    broken[cdn] = "地址解析到内网或本机，不下载"
    with pytest.raises(FetchError, match="^原站：HTTP 404；i0.wp.com：地址解析到内网或本机"):
        download(cdn)
    # 别的图床照旧只下一次。
    calls.clear()
    download("https://mmbiz.qpic.cn/a.png")
    assert calls == ["https://mmbiz.qpic.cn/a.png"]


class _PeerSocket:
    """只回对方地址的假连接，看它有没有被关掉。"""

    def __init__(self, peer: str):
        self.peer = peer
        self.closed = False

    def getpeername(self):
        return (self.peer, 443)

    def close(self):
        self.closed = True


def test_proxy_fake_ip_is_allowed_only_for_the_known_image_hosts(monkeypatch):
    """Mac mini 上的代理开着 fake-ip：容器里 i0.wp.com、stratechery.com 都解析成 198.18.x.x，连上去由代理按域名转。
    11-09 夜里 300 个新地址因此一张没下下来（先下原站也一样被拦）。这几个固定的图床放行假地址；
    别的域名解析成假地址照旧不连：代理背后连到哪里这边看不到，那个域名真正的地址可能在内网。"""
    assert proxy_fake_ip("198.18.0.7") and proxy_fake_ip("198.19.255.254") and proxy_fake_ip("::ffff:198.18.0.7")
    for other in ("198.17.255.255", "198.20.0.1", "10.0.0.1", "1.1.1.1", "::1", "不是地址"):
        assert not proxy_fake_ip(other), other
    assert blocked_address("198.18.0.7")  # 假地址本身仍不算公网
    for host in ("stratechery.com", "www.stratechery.com", "i0.wp.com", "I3.WP.COM", "stratechery.com."):
        check_address(host, "198.18.0.7")
    with pytest.raises(FetchError, match=r"^地址解析到代理的假地址，不下载（evil\.example → 198\.18\.0\.7）$"):
        check_address("evil.example", "198.18.0.7")
    # 只认整个域名，后缀、前缀像的都不算。
    for host in ("stratechery.com.evil.example", "evilstratechery.com", "x.i0.wp.com", "i9.wp.com", "wp.com"):
        with pytest.raises(FetchError, match="^地址解析到代理的假地址"):
            check_address(host, "198.18.0.7")
    # 放行的只是代理假地址那一段：这几个图床解析到真正的内网、本机照样不连。
    for address in ("10.0.0.5", "127.0.0.1", "192.168.1.1", "100.101.102.103"):
        with pytest.raises(FetchError, match=r"^地址解析到内网或本机，不下载（stratechery\.com → "):
            check_address("stratechery.com", address)
    check_address("example.com", "1.1.1.1")

    # 下载前先解析一遍：每个地址都要能连。
    answers = {
        "stratechery.com": ["198.18.0.7"],
        "i0.wp.com": ["198.18.0.8"],
        "evil.example": ["198.18.0.9"],
        "mixed.example": ["1.1.1.1", "10.0.0.1"],
    }

    def resolve(host, *_args, **_kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 0)) for address in answers[host]]

    monkeypatch.setattr(remote_images.socket, "getaddrinfo", resolve)
    _check_host("stratechery.com")
    _check_host("i0.wp.com")
    with pytest.raises(FetchError, match="^地址解析到代理的假地址"):
        _check_host("evil.example")
    with pytest.raises(FetchError, match=r"^地址解析到内网或本机，不下载（mixed\.example → 10\.0\.0\.1）$"):
        _check_host("mixed.example")

    # 建连接时再核一遍：跳转到别的域名、解析结果中途变了，连上的是假地址也断开。
    opened: list[_PeerSocket] = []

    def connect(_address, *_args, **_kwargs):
        opened.append(_PeerSocket("198.18.0.7"))
        return opened[-1]

    monkeypatch.setattr(remote_images.socket, "create_connection", connect)
    assert _checked_create_connection(("i0.wp.com", 443), 3) is opened[0] and not opened[0].closed
    with pytest.raises(FetchError, match="^地址解析到代理的假地址"):
        _checked_create_connection(("evil.example", 443), 3)
    assert opened[1].closed


def test_wechat_image_cdn_downloads_through_the_proxy_fake_ip(monkeypatch):
    """11-08 起新抓的公众号文章，图在微信图床 mmbiz.qpic.cn，Mac mini 上也解析成 198.18.x.x，一张都没下下来，
    文章页全是「外部图片已省略」。微信图床也放行假地址：只认这一个域名，长得像的照旧不连，解析到真正的内网照旧不连。
    请求不带 Referer：微信图床对外站的 Referer 回占位图。"""
    check_address("mmbiz.qpic.cn", "198.18.0.12")
    check_address("MMBIZ.QPIC.CN.", "198.18.0.12")
    for host in ("qpic.cn", "x.mmbiz.qpic.cn", "mmbiz.qpic.cn.evil.example", "evilmmbiz.qpic.cn"):
        with pytest.raises(FetchError, match="^地址解析到代理的假地址"):
            check_address(host, "198.18.0.12")
    with pytest.raises(FetchError, match=r"^地址解析到内网或本机，不下载（mmbiz\.qpic\.cn → 10\.0\.0\.5）$"):
        check_address("mmbiz.qpic.cn", "10.0.0.5")

    monkeypatch.setattr(
        remote_images.socket, "getaddrinfo",
        lambda host, *_a, **_k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("198.18.0.12", 0))],
    )
    sent: list[tuple[str, dict]] = []

    class _Response:
        headers = {"Content-Type": "image/png"}

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def __init__(self):
            self.body = [_png()]

        def read(self, _size):
            return self.body.pop() if self.body else b""

    class _Opener:
        def open(self, request, timeout):
            sent.append((request.full_url, dict(request.header_items())))
            return _Response()

    monkeypatch.setattr(remote_images, "_opener", _Opener)
    url = "https://mmbiz.qpic.cn/mmbiz_png/AbCdEf/640?wx_fmt=png&from=appmsg"
    assert download(url)[1] == "image/png"
    assert [address for address, _headers in sent] == [url]
    assert not any(name.lower() == "referer" for name in sent[0][1])


def test_stratechery_image_downloads_through_the_proxy_fake_ip(monkeypatch):
    """修之前：原站 stratechery.com 和 CDN i0.wp.com 都解析到 198.18.x.x，download 两边都拦下，一张都不连。"""
    monkeypatch.setattr(
        remote_images.socket, "getaddrinfo",
        lambda host, *_a, **_k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("198.18.0.7", 0))],
    )
    opened: list[str] = []

    class _Response:
        headers = {"Content-Type": "image/png"}

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def __init__(self):
            self.body = [_png()]

        def read(self, _size):
            return self.body.pop() if self.body else b""

    class _Opener:
        def open(self, request, timeout):
            opened.append(request.full_url)
            return _Response()

    monkeypatch.setattr(remote_images, "_opener", _Opener)
    cdn = "https://i0.wp.com/stratechery.com/wp-content/uploads/2024/05/chart.png?resize=640%2C470&ssl=1"
    assert download(cdn)[1] == "image/png"
    assert opened == ["https://stratechery.com/wp-content/uploads/2024/05/chart.png"]
    # 正文里别的域名解析成假地址照旧不连。
    with pytest.raises(FetchError, match=r"^地址解析到代理的假地址，不下载（img\.example\.org → 198\.18\.0\.7）$"):
        download("https://img.example.org/a.png")
    assert len(opened) == 1


def test_connection_to_a_private_peer_is_dropped():
    # 域名先解析到公网、建连接时却连到了内网（DNS rebinding、跳转）：建连接这一步就断开。
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    try:
        with pytest.raises(FetchError):
            _checked_create_connection(server.getsockname(), 3)
    finally:
        server.close()


def test_image_extension_sniffs_content():
    assert image_extension(_png()) == ".png"
    assert image_extension(_png("JPEG")) == ".jpg"
    assert image_extension(_png("WEBP")) == ".webp"
    assert image_extension(_png("BMP")) == ".bmp"
    assert image_extension(b'<?xml version="1.0"?>\n<svg xmlns="http://www.w3.org/2000/svg"></svg>') == ".svg"
    assert image_extension(b"<html>", "text/html") == ""
    # 只看内容，不按 Content-Type 推：打着 image/* 的错误页、开头碰巧是 BM 的文字都不算图。
    assert image_extension(b"????", "image/jpeg") == ""
    assert image_extension(b"<html>not found</html>", "image/html") == ""
    assert image_extension(b"x", "image/") == ""
    assert image_extension(b"BMxxxx not a bmp", "text/html") == ""
    assert image_extension(b"\x89PNG\r\n\x1a\n....") == ""


def test_huge_images_are_not_downloaded(monkeypatch):
    from researchlib import remote_images

    monkeypatch.setattr(remote_images, "MAX_PIXELS", 50)
    assert image_extension(_png(size=(8, 8))) == ""
    assert image_extension(_png(size=(5, 5))) == ".png"


def test_addresses_with_an_embedded_private_ipv4_are_blocked():
    from researchlib.remote_images import blocked_address

    for address in ("64:ff9b::7f00:1", "64:ff9b::a00:1", "::7f00:1", "::ffff:10.0.0.1", "::1", "::"):
        assert blocked_address(address), address
    assert not blocked_address("64:ff9b::808:808")
    assert not blocked_address("8.8.8.8")


def test_ocr_chunks_count_each_image_once_and_skip_decorations():
    digest = "cd" * 32
    chunks = ocr_chunks([(digest, "拼多多二季度营收同比增长\n广告收入 1234 亿元"), (digest, "重复的图不算第二次"),
                         ("ef" * 32, "装饰")])
    assert [anchor for anchor, _text in chunks] == [image_anchor(digest)]
    assert "1234" in chunks[0][1]
    assert ocr_chunks([("aa" * 32, "字" * (OCR_MIN_CHARS - 1))]) == []


def _chat(*messages: tuple[str, bool, str]) -> dict:
    return normalize_units(
        {
            "kind": "chat",
            "blocks": [
                {"type": "message", "speaker": speaker, "self": own, "text": text} for speaker, own, text in messages
            ],
        }
    )


def test_ocr_chunks_skip_sentences_an_earlier_screenshot_already_had():
    """长群聊分几张截，后一张开头和上一张结尾重叠：重叠的那几条只进前一张的块，和文章页一样。
    「同意」这种短回复不算重叠，后面的图里照留。"""
    first = _chat(
        ("张三", False, "瑞幸和古茗都算头部，但瑞幸同店还有压力，开店速度也慢下来了"),
        ("王五", False, "同意"),
        ("", True, "美团守住了，内部也认为外卖这事基本缓过来了"),
    )
    second = _chat(
        ("", True, "美团守住了，内部也认为外卖这事基本缓过来了"),
        ("李四", False, "阿里四处开火，到处花钱，淘天的数据差的话股价会掉不少"),
        ("王五", False, "同意"),
    )
    chunks = ocr_chunks([("aa" * 32, "", first), ("bb" * 32, "", second)])
    assert [anchor for anchor, _text in chunks] == [image_anchor("aa" * 32), image_anchor("bb" * 32)]
    assert "外卖这事基本缓过来了" in chunks[0][1]
    assert "外卖这事基本缓过来了" not in chunks[1][1]
    assert "阿里四处开火" in chunks[1][1] and "王五：同意" in chunks[1][1]
    # 整张都是前面写过的几条，没有要切的。
    assert len(ocr_chunks([("aa" * 32, "", first), ("cc" * 32, "", first)])) == 1


def test_ocr_chunks_keep_text_without_structure_as_it_is():
    """全量重认以前的旧识图只有一段自由文字：照原样切块，不猜哪行是界面、谁说的。"""
    digest = "ab" * 32
    raw = "王小明\n一年的底线能不能稳定赚100亿，先把下限想清楚再谈扩张\n可按住转文字\n"
    chunks = ocr_chunks([(digest, raw)])
    assert chunks == [(image_anchor(digest), raw.strip())]
