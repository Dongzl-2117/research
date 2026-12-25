-- 文章里整段引来的几处（quote_blocks.py）：引的是谁，前面怎么引出来的，引了哪些字。搜索页、AI 整理照着写「文中引自 Bloomberg」。
-- 一篇一行，没有引别人的也有一行（空的），免得每晚重看。译文后来换过的（updated_at 比 made_at 新）重认。
-- 只新建一张表，不动现有的行。里面的两千多行由网站启动以后在后台补上，不到一分钟，不花钱。
CREATE TABLE IF NOT EXISTS quote_blocks (
  article_id bigint PRIMARY KEY REFERENCES articles (id) ON DELETE CASCADE,
  blocks jsonb NOT NULL,
  version integer NOT NULL,
  made_at timestamptz NOT NULL DEFAULT now()
);
