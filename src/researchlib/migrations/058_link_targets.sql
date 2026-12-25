-- Stratechery 会员源的正文里，链接写的是它自己的跳转地址，看不出去的是哪一篇（link_targets.py）。问过的一个一行：去哪个网址。
-- link 是跳转地址的 sha256：原地址里带着订阅者自己的标记，不另抄一份。target 是空的，是它答了、但没有去向。
-- 只新建一张表，不动现有的行。
CREATE TABLE IF NOT EXISTS link_targets (
  link text PRIMARY KEY,
  target text NOT NULL,
  asked_at timestamptz NOT NULL DEFAULT now()
);
