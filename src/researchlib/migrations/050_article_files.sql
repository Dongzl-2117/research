-- 作者跟帖子一起发的文件（PDF、电子书、Word、表格）：正文里写的是归档里的相对地址，网站上点开是 404。
-- 导入时把文件按内容哈希存进 DATA_DIR/files/，这里记哪篇的哪个链接对着哪个文件（researchlib.attachments），
-- 和图片（article_images）一个做法。
-- original_ref：正文链接里写的地址，解码以后的；name：作者发的时候的文件名，下载用。
-- 只新建一张表，不动现有的行。已经入库的帖子等下一次整包导入（星球每次抓取都会）补上。
CREATE TABLE IF NOT EXISTS article_files (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  article_id bigint NOT NULL REFERENCES articles (id) ON DELETE CASCADE,
  source_id text NOT NULL,
  original_ref text NOT NULL,
  name text NOT NULL,
  storage_path text NOT NULL,
  content_hash text NOT NULL,
  bytes bigint NOT NULL,
  UNIQUE (article_id, original_ref)
);
