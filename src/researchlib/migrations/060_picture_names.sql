-- 来源作者在他贴的截图里还用过的名字（config/sources.yaml 的 picture_names），启动时由 sync_sources 写入。
-- 只加一列，不动现有的行。
ALTER TABLE sources ADD COLUMN IF NOT EXISTS picture_names text[] NOT NULL DEFAULT '{}';
