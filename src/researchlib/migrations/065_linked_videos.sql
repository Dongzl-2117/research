-- 正文里链到的微信视频号视频：发布者、简介、封面（linked_videos.py，见 docs/ingest.md「视频号链接」）。
-- 简介是视频发布者写的，不是文章作者的话，所以单独存，不并进正文：摘要、判断、检索都读不到它。
-- key：链接 https://weixin.qq.com/sph/<key> 的最后一截。
-- gone：不为空就是打不开了（被微信下架），写着原因；页面上不显示，也不再当成没补的。
-- 只新建一张表，不动现有的行。
CREATE TABLE IF NOT EXISTS linked_videos (
  key text PRIMARY KEY,
  publisher text NOT NULL DEFAULT '',
  intro text NOT NULL DEFAULT '',
  published_at timestamptz,
  cover_path text NOT NULL DEFAULT '',
  gone text NOT NULL DEFAULT '',
  noted_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS linked_videos_cover ON linked_videos (cover_path) WHERE cover_path <> '';
