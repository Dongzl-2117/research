-- 采访里的话是谁说的（speakers.py，research-speakers）：Stratechery、晚点的采访，判断抄的原话多半是受访的人说的，
-- 不写就都算在来源的作者名下。空的：作者自己说的，或者认不出。
-- speaker_version：照第几版的认法认过，0 是没认过。只有配置里写了 interviews: true 的来源才认，别的来源不看这一列。
-- 加两列有默认值的列不改写已有的行，锁一瞬间。填旧的由网站启动时在后台做，只动这两个来源、不调模型。
ALTER TABLE company_views ADD COLUMN IF NOT EXISTS speaker text NOT NULL DEFAULT '';
ALTER TABLE company_views ADD COLUMN IF NOT EXISTS speaker_version smallint NOT NULL DEFAULT 0;
