-- 来源类型加一种 disclosure：公司在财报以外发的官方文件（招股书、投资者关系活动记录表），从官方披露网站下载、转成文字。
-- 只换 sources 表上的一条约束，不动文章；表里十来行，瞬间跑完，重复跑结果一样。
ALTER TABLE sources DROP CONSTRAINT IF EXISTS sources_kind_check;
ALTER TABLE sources ADD CONSTRAINT sources_kind_check
  CHECK (kind IN ('wechat_mp', 'zsxq', 'feishu', 'markdown', 'filing', 'disclosure'));
