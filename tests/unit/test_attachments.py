"""跟帖子一起发的文件：正文里的链接怎么认、怎么存、怎么换成站内地址。"""

from researchlib import attachments
from researchlib.present_text import present_article_text

BODY = """## 附件

- 📎 [研报 (1).pdf](../../files/41_%E7%A0%94%E6%8A%A5%20%281%29.pdf) (4.2 MB)
- 📎 [【合集】[精校版].epub](../../files/42_book.epub) (1.8 MB)
- 📎 没下到的.docx (0.0 MB) — 未下载（download_url refused code=1030 权限不足，无权该请求）

![图](../../files/43_x.png) [外链](https://example.com/files/a.pdf) [锚点](#files/a)
[别篇](../2025/别篇.md) [站内](/files/aa/x.pdf)
"""


def test_only_links_into_the_archive_files_folder_count():
    assert attachments.file_links(BODY) == [
        ("../../files/41_研报 (1).pdf", "研报 (1).pdf"),
        ("../../files/42_book.epub", "【合集】[精校版].epub"),
    ]


def test_a_link_cannot_reach_outside_the_archive(tmp_path):
    root = tmp_path / "archive"
    page = root / "md" / "2025" / "帖子.md"
    page.parent.mkdir(parents=True)
    (root / "files").mkdir()
    (root / "files" / "41_a.pdf").write_bytes(b"%PDF")
    (tmp_path / "files").mkdir()
    (tmp_path / "files" / "secret.pdf").write_bytes(b"%PDF")
    (root / "files" / "link.pdf").symlink_to(tmp_path / "files" / "secret.pdf")
    assert attachments.resolve("../../files/41_a.pdf", page, [root]) == (root / "files" / "41_a.pdf").resolve()
    for ref in ("../../../files/secret.pdf", "../../files/link.pdf", "../../files/没有.pdf", "../../files", "a\0b"):
        assert attachments.resolve(ref, page, [root]) is None


def test_the_same_file_is_stored_once_under_its_hash(tmp_path):
    first, second, odd = tmp_path / "1_a.PDF", tmp_path / "2_b.pdf", tmp_path / "3_c.网页"
    first.write_bytes(b"%PDF same")
    second.write_bytes(b"%PDF same")
    odd.write_bytes(b"<script>")
    digest, relative = attachments.store_file(tmp_path / "data", "star", first)
    assert attachments.store_file(tmp_path / "data", "star", second) == (digest, relative)
    assert relative == f"star/{digest[:2]}/{digest}.pdf"
    assert (tmp_path / "data" / "files" / relative).read_bytes() == b"%PDF same"
    # 认不出的扩展名不照抄：存着的东西不会被当成网页打开。
    assert attachments.store_file(tmp_path / "data", "star", odd)[1].endswith(".bin")
    assert not list((tmp_path / "data").rglob("*.part"))


def test_links_become_site_addresses_in_pages_and_markdown():
    digest = "ab" * 32
    mapping = attachments.addresses([
        {"original_ref": "../../files/41_研报 (1).pdf", "name": "研报 (1).pdf", "content_hash": digest},
    ])
    site = "/files/abababababababab/%E7%A0%94%E6%8A%A5%20%281%29.pdf"
    assert mapping == {"../../files/41_研报 (1).pdf": site}
    other = '<a href="../../files/42_book.epub">书</a>'
    html = f'<a href="../../files/41_%E7%A0%94%E6%8A%A5%20%281%29.pdf">研报</a> {other}'
    assert attachments.link_html(html, mapping) == f'<a href="{site}">研报</a> {other}'
    linked = attachments.link_markdown(BODY, mapping, "https://example.test")
    assert f"[研报 (1).pdf](https://example.test{site})" in linked
    assert "](../../files/42_book.epub)" in linked and "![图](../../files/43_x.png)" in linked


def test_the_reason_a_file_was_not_fetched_stays_off_the_page():
    shown = present_article_text(BODY)
    assert "- 📎 没下到的.docx (0.0 MB)（没有下载到）" in shown
    assert "1030" not in shown
