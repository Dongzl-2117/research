-- 公司页概览上，美股公司说的原因（财报里的半句英文）配的中文（filings/in_chinese.py，research-filings-chinese）。
-- 打开页面只查这张表，不调模型；页面上中文在上，英文小字在下。
-- 按英文原句的 md5 认：财报重转、filing_ledger 重算，原句没变就接着用，变了的当成新的一句。
-- chinese 是空的：译文里的数和原文对不上，wrong 写着哪里不对，tries 是试过几次；页面上只摆英文。
-- version 是提示词的版本，改了以后照旧先用着，下一次跑的时候重译。
-- 只新建一张表，不动现有的行。
CREATE TABLE IF NOT EXISTS filing_chinese (
  source_md5 text PRIMARY KEY,
  source text NOT NULL,
  chinese text NOT NULL DEFAULT '',
  version integer NOT NULL,
  tries integer NOT NULL DEFAULT 1,
  wrong text NOT NULL DEFAULT '',
  updated_at timestamptz NOT NULL DEFAULT now()
);
