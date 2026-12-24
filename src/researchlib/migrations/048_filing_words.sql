-- 公司页概览头一块「公司自述」（filings/in_their_words.py，research-filings-words）：从财报里挑出来的几处原话。
-- 打开页面只查这张表，不调模型。
-- 挑一次写一行，旧的留着：新的挑坏了能退回上一份。页面取这家公司 status = 'ok' 里最新的一行，draft 是试挑的，页面不显示。
-- filings：读的是哪几份财报（articles.id，年报在前）；换了一期就重挑。version 是提示词的版本。
-- words：[{name, article_id, ord, title, text, said, zh}]，排好了顺序。said 是照抄的原话，zh 是英文的配的中文；text 是
--   当时那一段的原样，财报重转以后照它找现在的位置（chunks.moved_links）。stats：用量、没核平的毛病。
-- 只新建一张表，不动现有的行。
CREATE TABLE IF NOT EXISTS filing_words (
  id bigserial PRIMARY KEY,
  company_id bigint NOT NULL REFERENCES companies (id) ON DELETE CASCADE,
  version integer NOT NULL,
  filings bigint[] NOT NULL,
  status text NOT NULL DEFAULT 'ok',
  words jsonb NOT NULL DEFAULT '[]'::jsonb,
  stats jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS filing_words_latest ON filing_words (company_id, status, created_at DESC);
