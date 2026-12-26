-- 一个来源里另成一栏的文章写什么名字（config/sources.yaml 的 columns，bylines.py），空着的写来源的作者。启动时照图片里的字写入。
-- 只加一列，不动现有的行。
ALTER TABLE articles ADD COLUMN IF NOT EXISTS byline text NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS articles_byline_idx ON articles (byline) WHERE byline <> '';
