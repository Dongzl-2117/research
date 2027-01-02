-- 列表、检索、按天、公司页都带着同一组条件：不是短帖、不是网友帖、标题不是「图片」评论壳（visibility.visible_sql、
-- author_voice.site_visible_sql）。这几样写在 raw_meta 这块 JSON 里，没有索引装着，所以每条 SQL 都把三万行连同
-- JSON 读一遍、拆三遍：一条二三十毫秒，首页、按天、公司列表各有两三条，一次搜索有七八条。
-- 条件写进索引，拆 JSON 只在存文章时做一次。索引里带着这些 SQL 要用的几列，查的时候不用再回表读。
-- 条件要和上面那几个函数写出来的一字不差，规划器才认得；tests/integration/test_shown_index.py 守着。
CREATE INDEX IF NOT EXISTS articles_shown_idx ON articles (id)
  INCLUDE (source_id, published_at, duplicate_of, content_hash, ocr_hash, byline)
  WHERE coalesce(raw_meta->>'poster_role', '') <> 'guest'
    AND title !~ '^「图片」\s*评论（'
    AND coalesce(raw_meta->>'hidden', '') = '';
-- 首页一天一天翻：哪几天有文章、一天几篇。
CREATE INDEX IF NOT EXISTS articles_shown_day_idx
  ON articles (date_trunc('day', published_at AT TIME ZONE 'Asia/Shanghai'), published_at, id)
  INCLUDE (source_id)
  WHERE duplicate_of IS NULL
    AND coalesce(raw_meta->>'poster_role', '') <> 'guest'
    AND title !~ '^「图片」\s*评论（'
    AND coalesce(raw_meta->>'hidden', '') = '';
-- 一位作者的文章，新的在前。
CREATE INDEX IF NOT EXISTS articles_shown_source_idx ON articles (source_id, published_at DESC NULLS LAST, id DESC)
  WHERE duplicate_of IS NULL
    AND coalesce(raw_meta->>'poster_role', '') <> 'guest'
    AND title !~ '^「图片」\s*评论（'
    AND coalesce(raw_meta->>'hidden', '') = '';
-- 公司列表数每家有几条判断（views.REAL_VIEW_SQL）。
CREATE INDEX IF NOT EXISTS company_views_real_idx ON company_views (company_id, article_id) INCLUDE (stance)
  WHERE about AND btrim(judgment) <> ''
    AND stance IN ('positive', 'negative', 'neutral', 'mixed')
    AND judgment ~ '[[:alnum:]一-鿿]';
-- 数篇数时找截图里写着这个词的帖（retrieval._article_match）。全部段落的那个索引先找出两万多段，再一段段读出来看是不是
-- 截图，只留九百段。
CREATE INDEX IF NOT EXISTS article_chunks_ocr_tsv_idx ON article_chunks USING gin (search_tsv) WHERE lang = 'ocr';
-- 只读索引要靠「这一页的行人人可见」的标记，改过的页要等 VACUUM 才重新标上。默认攒到两成的行才做，这里改成百分之二。
ALTER TABLE articles SET (autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_insert_scale_factor = 0.02);
ALTER TABLE company_views SET (autovacuum_vacuum_scale_factor = 0.02, autovacuum_vacuum_insert_scale_factor = 0.02);
