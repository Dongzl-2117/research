-- 读者在问库里问到、公司种子里没有的上市公司，现添一行（filings/on_request.py，见 docs/filings.md「没收录的公司」）。
-- asked_at：第一次问到的时候。空的是种子里的；有值的不抽判断（要花模型钱），公司列表也不列。
-- listing：每天到哪里查它的财报，{"market", "code", "org", "year_end", "release"}。config/filings.yaml 里列着的公司不写。
-- 只加两列，不动现有的行。
ALTER TABLE companies
  ADD COLUMN IF NOT EXISTS asked_at timestamptz,
  ADD COLUMN IF NOT EXISTS listing jsonb;
