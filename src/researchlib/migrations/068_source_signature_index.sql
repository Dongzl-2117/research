-- 打开一篇文章、存一篇文章、夜里逐篇核对，都先看这个来源从上次以后变没变（boilerplate._signature）：几篇、最近什么时候改过、
-- 几张图。以前为这三个数把整张文章表和图片表读一遍，不在内存里时要六十毫秒。列都在索引里，就不用碰表。
CREATE INDEX IF NOT EXISTS articles_written_idx ON articles (source_id, updated_at) WHERE duplicate_of IS NULL;
CREATE INDEX IF NOT EXISTS article_images_source_idx ON article_images (source_id);
