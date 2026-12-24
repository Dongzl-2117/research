-- 每家公司一份研究报告（company_report/，见 docs/company-report.md）。research-company-report 离线写好存在这里，
-- 公司页只读这张表，不调模型。
-- 一次写一行，旧的留着：写坏了能退回上一份，也比得出两版差在哪里。页面取这家公司 status = 'ok' 里最新的一行。
-- body：Markdown，句子后面的 [n] 是第 n 条出处；cited：[{n, article_id, ord, last, lang, url, author, source, title,
--   date, text}]，text 是当时那一段的原话，文章重切以后照它找回现在的位置（chunks.moved_links）。
-- stats：用量、花费、用时、核对剩下的毛病；work：每一步交回来的东西（笔记、提纲、初稿、改了哪几句），给维护的人看。
-- status：ok 是写完、核过的；draft 是试写的，页面不显示；failed 是半路停了，error 写着为什么。
-- 只新建一张表，不动现有的行。
CREATE TABLE IF NOT EXISTS company_reports (
  id bigserial PRIMARY KEY,
  company_id bigint NOT NULL REFERENCES companies (id) ON DELETE CASCADE,
  version integer NOT NULL,
  status text NOT NULL DEFAULT 'draft',
  model text NOT NULL DEFAULT '',
  body text NOT NULL DEFAULT '',
  cited jsonb NOT NULL DEFAULT '[]'::jsonb,
  stats jsonb NOT NULL DEFAULT '{}'::jsonb,
  work jsonb NOT NULL DEFAULT '{}'::jsonb,
  error text NOT NULL DEFAULT '',
  created_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz
);

CREATE INDEX IF NOT EXISTS company_reports_latest ON company_reports (company_id, status, created_at DESC);
