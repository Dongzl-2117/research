-- 英文财报整份配的中文（filings/passages.py，research-filings-translate）。官方的正文一个字不动，中文另存，
-- 打开页面只查表，不调模型；页面上中文在上，英文小字在下。
-- filing_passages：一段一行，按英文原句（连同配上的单位）的 md5 认，同一段在几份财报里出现只译一次；小标题、行名
-- 前面接公司代码再算 md5。chinese 是空的：数和原文对不上（wrong 写着哪里不对），或者本来就不用译，页面上只摆英文。
-- filing_terms：一家公司定好的叫法（门店、会员、业务叫什么），几份财报照着用。
-- filing_passage_runs：哪一份译过了，body_md5 是译的那一版正文，left_over 是还有几段没有中文。
-- 只新建三张表，不动现有的行。
CREATE TABLE IF NOT EXISTS filing_passages (
  source_md5 text PRIMARY KEY,
  chinese text NOT NULL DEFAULT '',
  version integer NOT NULL,
  wrong text NOT NULL DEFAULT '',
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS filing_terms (
  code text PRIMARY KEY,
  names jsonb NOT NULL,
  version integer NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS filing_passage_runs (
  article_id bigint PRIMARY KEY REFERENCES articles(id) ON DELETE CASCADE,
  body_md5 text NOT NULL,
  version integer NOT NULL,
  left_over integer NOT NULL DEFAULT 0,
  tries integer NOT NULL DEFAULT 1,
  updated_at timestamptz NOT NULL DEFAULT now()
);
