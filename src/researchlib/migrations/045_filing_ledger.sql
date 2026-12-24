-- 每份财报里认出来的数：收入、毛利、净利润、现金流、资本开支，收入分成哪几块，几张报表在第几段（filings/books.py）。
-- 财报区和公司页打开时只查这张表。存段落的时候一起写；version 是认法的版本，改了以后启动时在后台重算。
-- 只加一张表，不动现有的行；财报删了跟着删。
CREATE TABLE IF NOT EXISTS filing_ledger (
  article_id bigint PRIMARY KEY REFERENCES articles (id) ON DELETE CASCADE,
  version integer NOT NULL,
  body jsonb NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now()
);
