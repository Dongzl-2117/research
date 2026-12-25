-- 公司页上作者的英文原话，有的是他在文章里引来的（cited.py）：记下引自哪里，页面上写在原话后面，不算成他说的。
-- 作者自己说的是空串。只加一列，默认空串，不动现有的字；网站启动以后在后台把三千多行重对一遍（quote_chinese.VERSION 2），
-- 几分钟，不花钱。
ALTER TABLE quote_chinese ADD COLUMN IF NOT EXISTS cited text NOT NULL DEFAULT '';
