-- 来源类型加一种 filing：公司财报（从官方披露网站下载的 PDF 转成的文字）。
-- 只换 sources 表上的一条约束，不动文章；表里十来行，瞬间跑完，重复跑结果一样。
ALTER TABLE sources DROP CONSTRAINT IF EXISTS sources_kind_check;
ALTER TABLE sources ADD CONSTRAINT sources_kind_check
  CHECK (kind IN ('wechat_mp', 'zsxq', 'feishu', 'markdown', 'filing'));
