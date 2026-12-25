-- 公司自己答「怎么赚钱、对手是谁、凭什么赢、往哪走、有什么风险」的原话（filings/on_subjects.py，research-filings-words）。
-- 搜「茅台的护城河」时第一页摆的那一段从这里取，不调模型。和 filing_words（迁移 048）一样，挑一次写一行，旧的留着，用的是
-- status = 'ok' 里最新的一行，draft 是试挑的。words 里的 name 是答哪一样（生意、对手、长处、战略、风险），一样一到三处，
-- 好的在前；一处也没挑出来的存空的，不再问。
-- 只新建一张表，不动现有的行。
CREATE TABLE IF NOT EXISTS subject_words (
  id bigserial PRIMARY KEY,
  company_id bigint NOT NULL REFERENCES companies (id) ON DELETE CASCADE,
  version integer NOT NULL,
  filings bigint[] NOT NULL,
  status text NOT NULL DEFAULT 'ok',
  words jsonb NOT NULL DEFAULT '[]'::jsonb,
  stats jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS subject_words_latest ON subject_words (company_id, status, created_at DESC);
