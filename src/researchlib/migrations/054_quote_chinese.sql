-- 公司页上作者的英文原话配的中文（quote_chinese.py，research-quote-chinese）：从站内译文里挑出对应的那一句，不调模型。
-- 判断、同篇其他判断、主要论点底下的原话都在这里查，中文在上，英文小字在下。quote_md5 按原话的字母和数字算，引号、空格写法不同的是同一句。
-- chinese 是空串的是对过、没找到的，页面上只摆英文；文章的译文后来换过的（updated_at 比 made_at 新）重对。
-- 只新建一张表，不动现有的行。里面的三千多行由网站启动以后在后台补上，几分钟，不花钱。
CREATE TABLE IF NOT EXISTS quote_chinese (
  article_id bigint NOT NULL REFERENCES articles (id) ON DELETE CASCADE,
  quote_md5 text NOT NULL,
  chinese text NOT NULL,
  version integer NOT NULL,
  made_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (article_id, quote_md5)
);
