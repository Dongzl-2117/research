"""视频号链接：封面、发布者、简介存进库，放在链接下面；读者评论里贴的不放。不连网。"""

import io
import json
from datetime import datetime

from fastapi.testclient import TestClient
from PIL import Image

from researchlib import linked_videos
from researchlib.ingest.model import ParsedDoc
from researchlib.ingest.store import store_documents
from researchlib.remote_images import FetchError
from researchlib.sources import load_sources
from researchlib.textutil import SHANGHAI
from researchlib.web.app import create_app

LINK = "https://weixin.qq.com/sph/"


def _picture(_url):
    out = io.BytesIO()
    Image.new("RGB", (405, 720), "navy").save(out, "JPEG")
    return out.getvalue(), "image/jpeg"


def _no_picture(_url):
    raise FetchError("连不上")


def _post(conn, settings, topic, body):
    source = next(item for item in load_sources(settings.sources_path) if item.id == "fangwei-zsxq")
    head = f"# 产品效用\n\n- 作者：{source.author}\n"
    head += f"- 时间：2027-01-01 10:10 (UTC+8)\n- 类型：talk\n- topic_id：`{topic}`\n\n"
    store_documents(
        conn, source=source,
        docs=[ParsedDoc(f"md/2027/{topic}.md", f"产品效用 {topic}", datetime(2027, 1, 1, 10, 10, tzinfo=SHANGHAI),
                        head + body, {"format": "markdown", "topic_id": topic}, [])],
        data_dir=settings.data_dir, archive_files=1, images_in_archive=0, errors=[],
    )
    conn.commit()
    return conn.execute("SELECT id FROM articles WHERE external_id = %s", (f"md/2027/{topic}.md",)).fetchone()["id"]


def test_video_goes_under_its_link(conn, settings):
    article = _post(conn, settings, "111", f"他讲的有用性指的是产品效用，守得住自己的价格[视频号]({LINK}Aaaa1111)\n")
    assert [row["key"] for row in linked_videos.missing(conn)] == ["Aaaa1111"]
    lines = [
        json.dumps({"key": "Aaaa1111", "publisher": "王小明",
                    "intro": "股东大会上<b>讲可乐</b>。\n\n第二段。\n#价值投资 #可乐", "published": 1798715839,
                    "cover": "https://finder.video.qq.com/x"}),
        "不是 JSON",
        json.dumps({"key": "Bbbb2222", "gone": "视频因违规无法播放"}),
    ]
    report = linked_videos.add(conn, settings.data_dir, lines, fetch=_picture)
    assert report[0] == "Aaaa1111 存好了，有封面" and report[1].startswith("没存") and "打不开" in report[2]
    assert linked_videos.missing(conn) == []

    with TestClient(create_app(settings)) as client:
        page = client.get(f"/articles/{article}").text
        block = page.split('class="linked-video"', 1)[1].split("</aside>", 1)[0]
        assert "视频号「王小明」" in block and "第二段。" in block and "2026-12-31" in block
        assert "&lt;b&gt;讲可乐" in block and "#价值投资" not in block
        cover = block.split('src="', 1)[1].split('"', 1)[0]
        assert client.get(cover).status_code == 200
        # 简介是别人写的，不进正文，检索和摘要都读不到。
        assert "股东大会上" not in client.get(f"/api/v1/articles/{article}").text

    # 再存一次、封面这回没下来：字换新的，旧封面留着。
    again = json.dumps({"key": "Aaaa1111", "publisher": "王小明", "intro": "改过的简介", "cover": "https://x.test/y"})
    assert "封面没下来" in linked_videos.add(conn, settings.data_dir, [again], fetch=_no_picture)[0]
    (video,) = linked_videos.for_page(conn, f"{LINK}Aaaa1111")
    assert video["cover_path"] and video["intro"] == ["改过的简介"]

    gone = json.dumps({"key": "Aaaa1111", "gone": "已下架"})
    linked_videos.add(conn, settings.data_dir, [gone])
    with TestClient(create_app(settings)) as client:
        assert 'class="linked-video"' not in client.get(f"/articles/{article}").text
        assert client.get(cover).status_code == 404


def test_video_in_a_readers_comment_is_not_shown(conn, settings):
    article = _post(conn, settings, "222", "今天只说一句，商业模式比管理要紧得多。\n\n## 评论（1）\n\n"
                    f"- **李四**（2027-01-01 11:00）\n  看这个 [视频号]({LINK}Cccc3333)\n")
    line = json.dumps({"key": "Cccc3333", "publisher": "李四", "intro": "读者贴的"})
    linked_videos.add(conn, settings.data_dir, [line])
    with TestClient(create_app(settings)) as client:
        assert "读者贴的" not in client.get(f"/articles/{article}").text
