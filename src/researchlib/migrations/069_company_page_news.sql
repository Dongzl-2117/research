-- 公司页写好以后进库的资料，哪几篇已经看过、有没有用上（company_page/keep_up.py）。看过的不再交给模型。
-- result：same 页面上都有了、不用改；used 照它改了页面；left 有新东西但没放进页面，note 写着为什么。
-- 只新建一张表，不动现有的行。
CREATE TABLE IF NOT EXISTS company_page_news (
  company_id bigint NOT NULL REFERENCES companies (id) ON DELETE CASCADE,
  article_id bigint NOT NULL REFERENCES articles (id) ON DELETE CASCADE,
  result text NOT NULL CHECK (result IN ('same', 'used', 'left')),
  note text NOT NULL DEFAULT '',
  seen_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (company_id, article_id)
);
