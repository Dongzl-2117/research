-- 只写「抖音」、没写「字节跳动」的文章也算在讲字节跳动（company_seed.PRODUCTS）。这一列记是不是这样认出来的。
-- 只加一列，不动现有的行；哪几篇是，应用启动后后台重算提及时写。
ALTER TABLE article_mentions ADD COLUMN IF NOT EXISTS by_product boolean NOT NULL DEFAULT false;
