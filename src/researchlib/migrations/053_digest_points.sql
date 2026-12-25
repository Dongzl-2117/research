-- 有几十篇摘要的最后一条「要点」是代码：模型交回的 JSON 串了行，「……加息。".], "tags": ["技术泡沫」整个成了一条，后面跟着的几条是标签。
-- 从串行的地方切断，前面是要点就留着，后面的不要。新写的在 digest._points 里切。只动串了行的那几十行，重复跑结果一样。
UPDATE article_digests d
SET points = (
  SELECT coalesce(jsonb_agg(p.kept ORDER BY p.n) FILTER (WHERE p.kept <> ''), '[]'::jsonb)
  FROM (
    SELECT e.n, regexp_replace(e.point, '"?[\s.,\]\[]*"?tags"\s*:.*$', '') AS kept,
           bool_or(e.point ~ 'tags"\s*:') OVER (ORDER BY e.n ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS after
    FROM jsonb_array_elements_text(d.points) WITH ORDINALITY AS e(point, n)
  ) p
  WHERE p.after IS NOT TRUE
)
WHERE jsonb_typeof(d.points) = 'array' AND d.points::text ~ 'tags\\"\s*:';
