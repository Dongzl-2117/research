-- 公司页「概览」的新版内容，一家一份（company_page/，见 docs/company-page.md）。离线写好存在这里，公司页只读，不调模型。
-- 一次写一行，旧的留着，能退回上一份。页面取这家公司 status = 'ok' 里最新的一行；没有的公司照旧用原来的概览。
-- body：{lead, sections}，样子见 company_page/store.py 开头。正文里的出处写成 [字](/articles/编号?chunk=块号)。
-- cited：正文链到的每一段当时的原话，文章重切以后照它找回现在的位置（chunks.moved_links）。
-- status：ok 给页面用；draft 是试写的；failed 是半路停了，error 写着为什么。
-- 只新建一张表，不动现有的行。
CREATE TABLE IF NOT EXISTS company_pages (
  id bigserial PRIMARY KEY,
  company_id bigint NOT NULL REFERENCES companies (id) ON DELETE CASCADE,
  version integer NOT NULL,
  status text NOT NULL DEFAULT 'draft',
  model text NOT NULL DEFAULT '',
  body jsonb NOT NULL DEFAULT '{}'::jsonb,
  cited jsonb NOT NULL DEFAULT '[]'::jsonb,
  stats jsonb NOT NULL DEFAULT '{}'::jsonb,
  work jsonb NOT NULL DEFAULT '{}'::jsonb,
  error text NOT NULL DEFAULT '',
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS company_pages_latest ON company_pages (company_id, status, created_at DESC);
