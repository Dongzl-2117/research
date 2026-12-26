-- 财报里没放进正文的章节（企业管治、会计政策、重要事项这些）：阅读页折成一行放在原位，点开才取（filings/folded.py）。
-- 一处一行：接在正文第几块后面，原件第几页到第几页，最上面几节的名字，多少字，内容。不切段，不进搜索。
-- 只新建一张表，不动现有的行。内容由转换程序写：每天 22:10 的任务见转换程序的版本变了，自己重转、写进来。
CREATE TABLE IF NOT EXISTS filing_folds (
  article_id bigint NOT NULL REFERENCES articles (id) ON DELETE CASCADE,
  ord integer NOT NULL,
  after integer NOT NULL,
  first_page integer NOT NULL,
  last_page integer NOT NULL,
  titles jsonb NOT NULL DEFAULT '[]'::jsonb,
  size integer NOT NULL,
  body_md text NOT NULL,
  PRIMARY KEY (article_id, ord)
);
