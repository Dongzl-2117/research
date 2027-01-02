# 备份和定时任务

这个库的第一件事是保存全文。知识星球和公众号的原文随时可能被作者删掉，库里这份就是唯一的一份，所以要有备份，而且要定期确认备份真的恢复得出来。

全文、段落块、公司提及、摘要、观点、问库记录都在 Postgres 的 `pgdata` 卷里；图片在 `./data/images`，跟帖子一起发的文件（PDF、电子书）在 `./data/files`。`config/` 下的配置在 git 里。`.env` 里有口令，不进备份，自己另存一份。

## 定时脚本

| 脚本 | 做什么 |
| --- | --- |
| `scripts/backup.sh` | `pg_dump` 导出一份（custom 格式），用 `pg_restore --list` 读一遍确认完整，再增量同步图片和附件。导出保留 7 天（`KEEP_DAYS`；11-20 以前留 30 天，单份导出涨到 1.5 GB 以后 40 份占了 44 GB，把 Mac mini 的盘占到只剩 970 MB），过期的在开始导出前清掉，最近 3 份不管多旧都留着。导出与篇数共享一个 PostgreSQL 快照，图片同步成功后公布带 v2 标记的导出与篇数文件。自动上线遇到带新迁移的提交，上线前也跑一次（见 [deploy.md](deploy.md)「更新」） |
| `scripts/restore-check.sh` | 把最新一份导出恢复到本次专用临时库，v2 导出的恢复篇数必须与快照完全相等；旧档沿用原先的篇数下限。完成后清理临时库。不碰正式库 |
| `scripts/crawl-fangwei-mp.sh` | 方伟公众号抓取：和孤独进化体同一条路，容器里的 `research-crawl-wechat` 查最新文章，正文从公众号原文页取，写进 `data/inbox/fangwei-mp` 并导入（`--origin crawl`）；再把以前入库的老文章按原文页摆图一批（`research-place-wechat-images`，`PLACE_LIMIT` 默认 50 篇，不花钱），下载外链图片，新文章当场识图、整理判断、写摘要、给段落打分（`research-process-new`，见 [ingest.md](ingest.md)「新抓进来的当场处理」）。11 月 7 日以前用仓库外的 `dl.py`（极致了按段估图位置的正文），它写下的归档照旧每次重新导入 |
| `scripts/crawl-fangwei-zsxq.sh` | 方伟知识星球增量抓取（仓库里的 `scripts/zsxq/dl.py`，11-14 以前放在 `data/inbox/fangwei-zsxq/dl.py`、不在仓库里；数据写进 `data/inbox/fangwei-zsxq`；令牌 `ZSXQ_ACCESS_TOKEN` 和星球 ID `ZSXQ_GROUP_ID` 在 `~/zsxq/zsxq.env`），导入（`--origin crawl`），新帖当场识图、整理判断、写摘要、给段落打分（`research-process-new`），再补标题 |
| `scripts/crawl-gudujinhuati.sh` | 孤独进化体公众号抓取：容器里的 `research-crawl-wechat` 向极致了查最新文章（每次约 0.14 元，仓库根 `.env` 的 `DAJIALA_KEY`），正文从公众号原文页取，写进 `data/inbox/gudujinhuati` 并导入（`--origin crawl`）；再下载外链图片，新文章当场处理（`research-process-new`）。见 [ingest.md](ingest.md)「公众号定时抓取」「新抓进来的当场处理」 |
| `scripts/crawl-stratechery.sh` | Stratechery 白天那次抓取（11-20 起，Zhilin：「白天再加一次」）：读 `.env` 的 `STRATECHERY_RSS_URL`（不花钱，没设就跳过、记成功），导入、下图，新文章当场译制、整理判断、写摘要、打分（`research-process-new`）。夜间任务开头照旧再抓一次 |
| `scripts/crawl-latepost.sh` | 晚点LatePost 抓取：同一条路，每天两次，平时只查最新一页（`MAX_NEW` 默认 10；停过几天自己往前翻、每月多往前核几页，见 [ingest.md](ingest.md)「公众号定时抓取」），写进 `data/inbox/latepost` 并导入；正文取自极致了的那些按原文页摆图、补图一批（`research-place-wechat-images`，`PLACE_LIMIT` 默认 60）；再下载外链图片，这次新进来的当场处理（`research-process-new`，`PROCESS_NEW=0` 就跳过）。历史回填不在这个脚本里，见 [ingest.md](ingest.md)「晚点LatePost」 |
| `scripts/crawl-filings.sh` | 公司财报：到港交所披露易、巨潮资讯网、美国证监会查 `config/filings.yaml` 里的公司有没有新财报，下载、转成文字入库（美股要先设 `SEC_CONTACT_EMAIL`），抓取不调模型；抓完给公司页概览上新摆出来的英文原因配中文（`research-filings-chinese`，头一次两三美分，平常是零），给出了新财报的公司重挑「公司自述」、论点下面的「公司说」、搜索里公司答的五样（`research-filings-words`，三样一共一家七八美分，每样一晚最多 12 家）；再查年报、招股书、公告、投资者问答、逐字稿（`research-crawl-disclosures`，不调模型），给新登的美股公告写中文标题（`research-filings-headlines`，一份 0.2 到 0.3 美分），把新登的英文逐字稿、美股公告译成中文，给新来的英文财报整份配中文（`research-filings-translate`，一份几分到几角钱，一次最多 30 份）。财报一次最多 90 分钟（`MAX_MINUTES`），没做完的第二天接着做。见 [filings.md](filings.md) |
| `scripts/nightly.sh` | 夜间补齐，见下面 |

都通过 `docker compose exec` 在容器里跑，不需要在宿主机装 Postgres 客户端。

```bash
BACKUP_DIR=/Volumes/备份盘/research scripts/backup.sh
BACKUP_DIR=/Volumes/备份盘/research scripts/restore-check.sh
```

`BACKUP_DIR` 放另一块盘或云盘同步目录（比如 iCloud Drive 里的一个文件夹），不要和仓库、Docker 卷在同一块盘上：盘坏了两边一起没。目录结构：

```text
BACKUP_DIR/
  db/research-20261020-031700.dump
  db/research-20261020-031700.dump.articles
  images/<来源>/<内容哈希>
  files/<来源>/<内容哈希>
  backup.log
  restore-check.log
```

图片和附件按内容哈希存，同名就是同一份，同步只增不删，库里误删了的在备份里还在。

## 夜间补齐

新抓进来的文章由抓取脚本当场处理（见 [ingest.md](ingest.md)「新抓进来的当场处理」）；没做完的、积压的、外链图片和论点由 `scripts/nightly.sh` 每晚各补一批，每一步有篇数上限，跑不完的下一晚接着补：

| 步骤 | 命令 | 上限 |
| --- | --- | --- |
| 模型余额 | `research-llm-balance`：问一次 DeepSeek 账户还剩多少（不调模型、不花钱），和前几晚的读数比出还够几天（见下面「模型余额」） | 每晚一次 |
| Stratechery 抓取 | `research-crawl-stratechery`：读 `.env` 的 `STRATECHERY_RSS_URL`，没设就跳过（见 [ingest.md](ingest.md)「Stratechery 每晚抓取」） | 每次最多 50 篇 |
| Stratechery 新文章 | `research-process-new --source stratechery`：这次新抓的当场译制、整理判断、写摘要、给段落打分，不占后面几步的上限 | 30 篇 |
| Stratechery 译制 | `research-translate --source stratechery`：以前没译完、冷却到期的 | `STRATECHERY_TRANSLATE_LIMIT`，默认 50 篇 |
| Stratechery 发布时刻 | `research-stratechery-times`：归档只记了日期的篇按官网接口补上钟点，不调模型；都有了就不连官网（见 [ingest.md](ingest.md)「Stratechery 的发布时刻」） | 没有上限，只看还没钟点的 |
| Stratechery 链接去向 | `research-link-targets`：会员源里的跳转链接逐个问一遍去哪里，页面上换成那个网址，不调模型（见 [ingest.md](ingest.md)「会员源里的跳转链接」） | 300 个，只问没问过的 |
| 外链图片 | `research-fetch-images --exit-code`：第一次下的地址大半下不来时退出码 3，这一步记失败（见 [ingest.md](ingest.md)「外链图片」） | `IMAGES_LIMIT`，默认 300 个地址 |
| 图片文字 | `research-ocr --engine vision`（`NIGHTLY_OCR=1` 时在 app 容器里走站内识图，见 [ocr.md](ocr.md)） | `OCR_LIMIT`，默认 400 张 |
| 旧文章重切 | `research-clean`：照现在的清洗、切段规则看一遍，字不一样的重切，不调模型（见 [retrieval.md](retrieval.md)「规则改了，旧文章夜里自己跟上」） | `CLEAN_LIMIT`，默认 300 篇 |
| 语义向量 | `research-embed`（没配 `EMBEDDING_BASE_URL` 时什么都不做）：改段落、写摘要和判断时向量当场算，这一步只补服务连不上时漏下的 | `EMBED_LIMIT`，默认 50000 块 |
| 观点 | `research-views` | `VIEWS_LIMIT`，默认 60 篇 |
| 摘要 | `research-digest` | `DIGEST_LIMIT`，默认 80 篇 |
| 论点 | `research-theses --refresh`：公司页「主要论点」，上次归完满四周、又多了三条以上新判断的公司，把新判断并进去，没变的不动（见 [llm.md](llm.md)「论点地图」） | `THESES_LIMIT`，默认 3 家，设 0 不更新；一个月最多 1 美元 |
| 公司页 | `research-company-page --refresh`：新进来的文章、财报里有页面上没有的，改受影响的那几句，没有新资料不调模型（见 [company-page.md](company-page.md)「新资料进来以后」） | `PAGES_REFRESH`，设 0 不改；每月上限在 `company_page/page_spend.py` |
| 原话配中文、注明出处 | `research-quote-chinese`：公司页上作者的英文原话，从站内译文里配上那一句中文；引来的、在图片里的注明是谁说的，不调模型（见 [llm.md](llm.md)「观点时间线」） | 没有上限，只做没认过的和译文换过的 |
| 引来的话 | `research-quote-blocks`：Stratechery 文章里整段引来的话是谁的，搜索页、AI 整理照着写「文中引自 Bloomberg」，不调模型（见 [search-page.md](search-page.md)） | 没有上限，只做没认过的和译文换过的 |

按表里的顺序跑。识图排在向量、观点、摘要前面：当天的截图帖先识出字，观点和摘要第一遍就读得到，图片文字块当晚就有向量。以前识图排在最后，截图帖当晚先拿一行正文抽观点（白花一次），第二晚才带着图里的字重抽。

观点、摘要、图片文字各自最多跑 `MINUTES` 分钟（默认 150）。某一步失败不影响后面的步骤。白天、部署和应用启动时都不跑这些。

### 模型余额

DeepSeek 从余额里扣，扣完的那一刻 AI 整理、译制、摘要、识图一起停。12-25 早上 07:36 就用完过一次：几条线程前一晚同时在正式库上试跑，加上夜里识的图，没有谁知道快到底了，07:50 在网站上问了一句才看到 `402 Insufficient Balance`。所以夜间一开头先问一次余额（`researchlib/llm_balance.py`），读数记在 `status/llm-balance.json` 的 `seen` 里，最多比 8 天。

- 不到 5 美元（人民币账户 35 元），或者照平常的用法不够 5 天，就算快用完了：`research-status` 说还有多少、够几天、去哪充，`/api/v1/status` 的 `llm-balance` 是 `failed`，每天早上的巡检读得到。
- 快用完了的那几晚不识积压的图（一晚 400 张约 2 美元，是夜里最大的一笔），剩下的留给提问和新文章。别的步骤照跑。充了值，下一晚自己接着识。
- 平常一天花多少，是每两次读数算一段、按长短取中间那一段的，不取平均；几段加起来不到一天半先不算，只说还有多少。12-26 以前取平均：前一天中午刚充过值，几条线程当天一起试跑，只比出半天就算成「够用 1 天」，那晚积压的图也没识，其实还有三百多元。真的天天这么花，中间那一段就是它，照样报。
- 两次读数之间变多了的是充过值，那一段不拿来算一天花多少。没问到（断网、接口换了样子）不算用完，也不盖掉上一次的读数，连着三晚没问到才报。
- 随时可以手动看：`docker compose exec app research-llm-balance`，退出码 4 是快用完了。

## 出问题才提示

每个定时脚本跑完把结果写进 `data/status/<任务>.json`（成功也写）。首页不再挂运维红条；出了问题由值班助手看：

```bash
docker compose exec app research-status   # 没问题打「没有要处理的」、退出码 0；有问题逐条打出来、退出码 1
```

从外面看同一份状态：`GET /api/v1/status`（11-27）。每个任务一条：`state` 是 `ok`、`failed`（最近一次失败）、`stale`（成功过，但超过了该有的间隔 `expected_within_hours`）、`unreadable`（状态文件读不出来）、`unknown`（这台机器上没跑过，不算问题），`at` 是最近一次的时间，`last_ok_at` 是最近一次成功；`llm` 一条是模型调用（连续失败几次、从什么时候起，`reason` 是哪一种：余额用完、密钥不认、接口太忙、连不上、没有凭证、别的）；`llm-balance` 一条带 `days_left`，照最近几天的用法余额还够几天；`theses` 一条是夜里更新「主要论点」的花费：`spent_usd` 这个月花了多少，`limit_usd` 是上限，`waiting` 是到了上限、等下个月的有几家，`failed` 是最近一晚没答好、旧的照旧摆着的几家，都不算问题；`company-pages` 一条是夜里照新资料改公司页的花费，字段一样，另有 `changed`（最近一晚改了几家）；`problems` 是 `research-status` 会打出来的条数，`commit` 是线上在跑的提交。云端的 AI 连不上 Mac mini，巡检和开工前读它。只给任务名、状态、时间，不带报错原文：`message` 是脚本错误输出的最后一行、模型接口的报错，里面可能有地址、路径、订阅凭证，网站又是公开的；原话仍在 Mac mini 上看。网站整个连不上（隧道断了）时这个接口也读不到，那种情况看 `/health` 是不是 530。

什么时候算有问题：

| 任务 | 什么时候提示 |
| --- | --- |
| 备份 | 最近一次失败、36 小时没成功，或上次备份完成时目的盘余量不够再写 5 份同等大小的导出 |
| 试恢复 | 最近一次失败，或 40 天没成功 |
| 方伟公众号抓取、方伟星球抓取、晚点LatePost抓取 | 最近一次失败，或 30 小时没成功（装了才看；晚点每天两次，30 小时就是连续两次都没跑成） |
| 孤独进化体抓取 | 最近一次失败，或 50 小时没成功（装了才看） |
| 公司财报抓取 | 最近一次失败，或 50 小时没成功（装了才看）。偶尔一次查不到、下不来不算失败：同一份或同一家连着三次没成，或者一家都没查到，才算 |
| 夜间补齐 | 有步骤失败（外链图片第一次下的地址大半下不来也算），或 50 小时没成功（装了才看） |
| 自动上线 | 拉代码、重建失败，重启后应用没起来，CI 没过，仓库不在 main 或有没提交的改动，6 小时取不到 main、查不到 CI，新提交被正在跑的任务挡了 3 小时，或者上一轮 2 小时还没跑完（装了才看） |
| 后台重算 | 应用启动后认重复、重算提及失败 |
| 外链图片下载 | 最近一次 `research-fetch-images`（定时抓取和夜间补齐都跑）第一次下的地址里，下不来的超过一半或够 20 个；提示里带原因类别和最多的域名，见 [ingest.md](ingest.md)「外链图片」 |
| LLM | 凭证不可用（DeepSeek key 缺失，或 Grok 登录失效），或连续失败 3 次 |
| DeepSeek 余额 | 剩得不到 5 美元（人民币账户 35 元），或照平常的用法不够 5 天；80 小时没问到也算 |

宿主机在开始导出前读取备份目的盘的可用空间，按最近一份已公布的压缩导出大小估算。空间不足会提前退出，保留已有备份。首次备份没有历史估值；已确认库明显缩小时，可为单次备份设置正整数 `BACKUP_EXPECTED_MIB` 指定预计导出大小。图片增量及同时运行的任务可能额外占用空间。完成同步、公布后会再检查一次，不够再写 5 份就提醒：正式库在同一块盘上，等到只够一份时库也快写不进去了。值班命令显示的是这次宿主机读数，时间见提示。

12-26 盘又只剩 1.3 GB。前两天合了十几个带迁移的提交，上线前各备一份，一份 2 GB，攒了 26 份 44 GB。同时查出两样毛病，都改了：

- 过期的导出以前在最后一步才清。盘一满，备份停在「核对可用空间」，过期的就再也清不掉，只会一直失败。现在先清再核对。
- 备份目录和正式库在同一块盘上，图片却实打实地存了两份，各 13 GB。现在新图片先用 APFS 克隆放进备份（`scripts/clone_media.py`）：两边各有一个文件，删一边、改一边都不影响另一边，只是共用同一份数据。以前已经存了两份的，12-26 逐个比对过、换成了克隆。备份目录换到别的盘上时克隆不了，照旧由 rsync 复制。
- 上线前的那一份也少备了：迁移只建表、加列、加索引的，动不了已有的数据，26 小时内有成功的备份就不另外备（`scripts/migration_adds.py` 认，认不出来的写法照样备）。12-25 上线的 12 个带迁移的提交里，会动数据的只有两个。

提示里带失败的那一步和错误输出的最后一行，比如「备份失败（10-20 03:17）：导出数据库失败（退出码 1）：…」。从没跑过的任务（没有状态文件）不提示，所以装好定时任务后先手动跑一次备份，确认 `data/status/backup.json` 写出来了。`--uninstall` 会删掉定时抓取、定时导入、夜间补齐和自动上线的状态文件，免得卸了以后还提示「太久没跑」；备份的留着。

## 用 launchd 定时跑

```bash
cd ~/research
BACKUP_DIR=~/research-backups scripts/install-launchd.sh   # 同盘先顶用；云盘目录另定
# 默认装方伟公众号、方伟星球、孤独进化体、晚点LatePost、Stratechery、公司财报的定时抓取；不要：INSTALL_CRAWL=0
# 以前装过的每小时 AIHOT 增量导入（ingest-aihot，已删）会顺手卸掉
# 不要夜间补齐：INSTALL_NIGHTLY=0；夜间也识别图片里的字（站内 vision，不走 ocr profile）：NIGHTLY_OCR=1
# 不要自动上线：INSTALL_DEPLOY=0
```

这些设置记在 `data/launchd.env`，以后重跑 `scripts/install-launchd.sh` 不用再写（命令行上设了的优先）。

装这些当前用户的定时任务（模板在 `deploy/launchd/`）：

| 任务 | 时间 |
| --- | --- |
| `com.zldong.research.nightly` | 每晚 00:37 |
| `com.zldong.research.backup` | 每晚 03:17 |
| `com.zldong.research.restore-check` | 每月 1 号 04:23 |
| `com.zldong.research.crawl-fangwei-mp` | 每天 08:10、20:10 |
| `com.zldong.research.crawl-latepost` | 每天 08:30、20:30（香港时间） |
| `com.zldong.research.crawl-fangwei-zsxq` | 每天 08:40、20:40 |
| `com.zldong.research.crawl-gudujinhuati` | 每天 09:20 |
| `com.zldong.research.crawl-stratechery` | 每天 21:15（香港时间） |
| `com.zldong.research.crawl-filings` | 每天 22:10（香港时间），第一次装上时先跑一次 |
| `com.zldong.research.deploy` | 每 2 分钟，装好时先跑一次（见 [deploy.md](deploy.md)「更新」） |

日志在 `~/Library/Logs/research/`。Mac mini 睡着时错过的那一次，醒来后 launchd 会补跑。卸载：

```bash
scripts/install-launchd.sh --uninstall
```

`BACKUP_DIR` 放在 iCloud Drive 或外接盘上时，launchd 跑的 `/bin/bash` 没有权限写那里，会报「Operation not permitted」（`data/status/backup.json` 记成失败）：在「系统设置 → 隐私与安全性 → 完全磁盘访问权限」里加上 `/bin/bash`。

## 真要恢复时

新库要先设好和正式库一样的分词参数，再 `pg_restore`：恢复时会重算全文索引，参数不一样，检索结果就和原来不一样。

```bash
docker compose up -d db
docker compose exec -T db dropdb -U research --if-exists research
docker compose exec -T db createdb -U research research
for s in punctuation_ignore seg_with_duality multi_short; do
  docker compose exec -T db psql -U research -d research -c "ALTER DATABASE research SET zhparser.$s = on"
done
docker compose exec -T db pg_restore -U research -d research --no-owner < /Volumes/备份盘/research/db/research-20261020-031700.dump
rsync -a /Volumes/备份盘/research/images/ ./data/images/
rsync -a /Volumes/备份盘/research/files/ ./data/files/
docker compose up -d
```

6000 篇的评测库导出约 10 秒、7.5MB，恢复约 45 秒（大部分时间在重算全文索引）。

### 夜间零产出与恢复原图核对

夜间脚本给摘要、观点、识图传 `--fail-empty`，把成功、失败与跳过或缺图数写进任务状态。有失败且一次也没有成功时返回 4；继续运行后续步骤并汇总错误。没有待办、已由其他进程处理、或图片正常识别为空文字时不单独告警。命令行手动运行可以选择同一参数。

月度试恢复在恢复库里读取各个图片路径及 SHA256，用宿主机 Python 3 逐个读取备份盘上的相应文件。记录总核验数，发现缺图、内容损坏或无效引用时任务失败。校验覆盖恢复库引用的本地图片和已下载外链图，读取量与这些备份文件的总大小相当。
