-- 问库每登记一次整合（新问、重新整合）记一行。按 IP 限次、全站每天的次数、每日金额熔断都数这张表（researchlib.ask.over_quota）。
-- client 是按访客 IP 算的带密钥哈希（web/owner.py 的 client_key），不存原始地址；站长的提问 owner 为真。
-- cost_usd 是这次整合按 stats.usage 和 DeepSeek 单价折算的美元，整合结束时写；还在整合的是 NULL，按 0 算。
CREATE TABLE IF NOT EXISTS ask_attempts (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  answer_id bigint NOT NULL REFERENCES llm_answers(id) ON DELETE CASCADE,
  kind text NOT NULL CHECK (kind IN ('ask', 'retry')),
  owner boolean NOT NULL DEFAULT false,
  client text NOT NULL DEFAULT '',
  cost_usd double precision,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ask_attempts_created_idx ON ask_attempts (created_at);
CREATE INDEX IF NOT EXISTS ask_attempts_answer_idx ON ask_attempts (answer_id);

-- 上线前 24 小时里登记的问库各补一行，上线当天的次数和花费不从零数起。只补没有记录的，重复跑不会多补。
-- 花费按 stats.usage 折算（不是数字的当 0，免得一条坏数据让启动时的迁移失败）：每百万 token 进 0.15、出 0.60 美元，北京时间工作日 9 到 12 点、14 到 18 点翻倍（llm_cost）。
INSERT INTO ask_attempts (answer_id, kind, owner, client, cost_usd, created_at)
SELECT a.id, 'ask', false, '',
       CASE WHEN a.stats ? 'usage' THEN
         (CASE WHEN jsonb_typeof(a.stats -> 'usage' -> 'prompt') = 'number'
               THEN (a.stats -> 'usage' ->> 'prompt')::numeric ELSE 0 END * 0.15
          + CASE WHEN jsonb_typeof(a.stats -> 'usage' -> 'completion') = 'number'
                 THEN (a.stats -> 'usage' ->> 'completion')::numeric ELSE 0 END * 0.60) / 1000000
         * CASE WHEN extract(isodow FROM a.updated_at AT TIME ZONE 'UTC') < 6
                 AND (extract(hour FROM a.updated_at AT TIME ZONE 'UTC') BETWEEN 1 AND 3
                      OR extract(hour FROM a.updated_at AT TIME ZONE 'UTC') BETWEEN 6 AND 9)
                THEN 2 ELSE 1 END
       END,
       a.created_at
FROM llm_answers a
WHERE a.created_at > now() - interval '24 hours'
  AND NOT EXISTS (SELECT 1 FROM ask_attempts t WHERE t.answer_id = a.id);
