-- 公司页「主要论点」下面的「公司说」（filings/on_theses.py，research-filings-words）：作者争的这件事，公司自己在财报里怎么说。
-- 打开页面只查这张表，不调模型。和 filing_words（迁移 048）一样，挑一次写一行，旧的留着，页面取 status = 'ok' 里最新的一行。
-- theses：挑的时候有哪几条论点（标题，照顺序）；论点重算过、标题变了就重配。words 里的 name 是配给哪一条的标题；
--   一条也没配上的存空的，不再问。
-- 只新建一张表，不动现有的行。
CREATE TABLE IF NOT EXISTS thesis_words (
  id bigserial PRIMARY KEY,
  company_id bigint NOT NULL REFERENCES companies (id) ON DELETE CASCADE,
  version integer NOT NULL,
  filings bigint[] NOT NULL,
  theses text[] NOT NULL,
  status text NOT NULL DEFAULT 'ok',
  words jsonb NOT NULL DEFAULT '[]'::jsonb,
  stats jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS thesis_words_latest ON thesis_words (company_id, status, created_at DESC);
