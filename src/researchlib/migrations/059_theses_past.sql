-- 公司页「主要论点」换下来的旧版本。夜里自己更新以后读着不对，research-theses --back 公司 退回上一版（theses.put_back）。
-- 只存以后换下来的，不动现有的行。

CREATE TABLE IF NOT EXISTS company_theses_past (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  company_id bigint NOT NULL REFERENCES companies (id) ON DELETE CASCADE,
  views_hash text NOT NULL,
  prompt_version integer NOT NULL,
  model text NOT NULL,
  theses jsonb NOT NULL,
  views_used integer NOT NULL,
  created_at timestamptz NOT NULL,
  replaced_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS company_theses_past_company_idx ON company_theses_past (company_id, id);
