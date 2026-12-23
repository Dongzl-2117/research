-- 读问题用的切词：每个字、每个词各一行，带它自己的词性，不拼二元组、不补子词。
-- 索引和短语查询照旧用库的默认设置（seg_with_duality、multi_short 都开着）：没进词典的词（抖音、人名）
-- 靠相邻单字拼成的二元组才搜得到。但二元组的词性只是后一个字的，读问题时照着它筛会丢字：
-- 「底和顶」切成「底和」（连词）「和顶」（动词），前一个被当虚词丢掉，只剩「和顶」。
-- 三个设置写在函数上，只在这一次调用里生效，出了函数自己恢复，不会漏到同一条连接后面的查询里。
-- 用 plpgsql 的 RETURN QUERY：整个结果在这一次调用里算完，不会边取边算。
-- 只建一个函数，不动任何表；重复跑结果一样。
-- 先调一次切词把 zhparser 载进这条连接：没载入时这三个设置还不认识，不是超级用户的角色建函数会被拒绝。
SELECT count(*) FROM ts_token_type('zhparser');
CREATE OR REPLACE FUNCTION query_tokens(input text)
RETURNS TABLE (token text, alias text)
LANGUAGE plpgsql STABLE
SET zhparser.seg_with_duality = off
SET zhparser.multi_short = off
SET zhparser.punctuation_ignore = on
AS $$
BEGIN
  RETURN QUERY
    SELECT p.token, t.alias
    FROM ts_parse('zhparser', input) WITH ORDINALITY AS p(tokid, token, n)
    JOIN ts_token_type('zhparser') t ON t.tokid = p.tokid
    ORDER BY p.n;
END
$$;
