# 检索、问库和给 AI 的接口

## 数据怎么组织

- **文章**：`articles`，原文 Markdown 和纯文本，带 zhparser 全文索引。
- **段落块**：`article_chunks`。正文按 Markdown 章节切，章节内按段落装箱，几百字一块，带章节标题和自己的全文索引。检索片段、问答引用、JSON 接口都落在块上，所以引用能精确到段落（`article_id` + `chunk`）。导入时自动切；`research-rebuild-chunks` 全部重切，连同图片文字块（`--ocr` 只切图片文字块，见 [ocr.md](ocr.md)）。进程启动时只给还没有块的文章补切。知识星球问答导出的小标题「提问（网友 → 方伟Rey）」「回答（方伟Rey）」当章节名时只留「提问」「回答」，检索结果、问库引用和接口里不带网友的昵称（已入库的由迁移 026 改掉）。检索文字（`articles.body_text`，卡片和接口列表的摘录从这里取）同样只留「提问」「回答」；接口给的原文去掉这两行括号里的名字，也去掉归档头那行「作者」（问答帖的作者是提问的网友）。已入库的检索文字和改动记录由迁移 027 改掉。
- **公司提及**：`article_mentions`，规则见 [mentions.md](mentions.md)。
- **LLM 摘要**：`article_digests`，按 `content_hash` 对齐正文，记着写它的提示词版本（`prompt_version`）。正文改过、摘要没重算时，页面和接口当作没有摘要；提示词版本旧了的照常显示，等批量任务重写。抓取脚本抓完补这一来源的，夜间任务每晚补一批，`research-digest` 可以手动补；网页不触发（11-14 起，见下面「网页不触发花钱的任务」）。应用启动和部署不会跑全库。
- **观点**：`company_views`，被深入谈到的公司的观点时间线，见下面「观点时间线」。不限持仓。
- **论点**：`company_theses`，把一家公司的观点归成几条论点，见下面「论点地图」。
- **失败记录**：`llm_failures`，摘要、观点、论点调用失败的次数，见下面「失败了怎么办」。
- **问答记录**：`llm_answers`，问题、范围、回答、出处、整合状态（`running` / `done` / `error`）和这次用到的检索词。

## 范围参数

页面、JSON 接口、MCP、问库都认同一组参数：

| 参数 | 含义 |
| --- | --- |
| `author` | 作者名（见 `/api/v1/authors`） |
| `source` | 来源 id |
| `company` | 公司 id（见 `/api/v1/companies`），只看提到它的文章 |
| `from` / `to` | `YYYY-MM-DD`，上海日历，含两端 |
| `article` | 只用这一篇（问库用） |

作者或来源不存在时返回 404，不会悄悄退回全库。

检索词可以是关键词也可以是一句话：每个实词自成一组，全部命中的排前面；`or` 表示任一，`-词` 排除，引号里的必须原样出现。细节见 [retrieval.md](retrieval.md)。

## 问库怎么找资料

召回和打分的细节、评测结果见 [retrieval.md](retrieval.md)。简单说：

1. 问题拆成公司（别名自动机）、作者、引号短语、排除词和检索词（zhparser 切词，按词性去掉虚词和套话）。
2. 每个词按全库块频算 IDF，常见词只打分不召回。召回走全文索引，几路合并：全部命中、公司文章里含这些词、标题命中、任一少见词；只问公司时按年份分层取。
3. BM25 乘覆盖率，加公司命中深度、标题上下文、相邻词组，问「最近」时按时间加权。
4. 每篇封顶几段；梳理类按年份摊开，「哪些作者」按作者摊开；只问几家公司（「美的和格力怎么比」）时，同时写到几家的和只写到一家的轮流取。同一段话（抄进几篇的、几篇里重复的引文）只给一次。

问的是财报这份文件的（「分析一下拼多多最近的财报」），把最近那一份从头读，最多占一半的份量；带的不是利润表，是公司自己报收入和利润的那一段，第一组先摆它（`ask.FIGURES_PICKS`），见 [filings.md](filings.md)「搜的、问的就是财报这份文件」。

材料里有公司财报的段落时，提示词多一段怎么用官方数字的规矩；财报不算作者，不进「哪些作者」「各方观点」这几种问法。见 [filings.md](filings.md)「问库怎么用」。

提交后先找一遍原文（40 段以内），和问题一起存进 `llm_answers`（`status = running`）就回。模型在后台读，页面隔几秒取一次 `/ask/{id}/part` 换上最上面那一块，读完就停；文章页上问的那几条取 `/ask/{id}/note`。不在一个请求里等模型：Cloudflare 大约 100 秒就会断开请求。

后台：先让模型给检索词补同义说法，再用扩充后的词检索一遍（240 段、18 万字以内），分批读、挑、排、核对（见下面「怎么挑、怎么排」）。各批同时读（默认 6 批，`ASK_MAP_WORKERS`），用问库自己的一份并发上限，不占摘要、观点、识图共用的 `RESEARCH_LLM_CONCURRENCY`。分批读默认用 high 档、每次最多 32768 token、每批最多等 3 分钟（`ASK_MAP_EFFORT`、`ASK_MAP_MAX_TOKENS`、`ASK_MAP_TIMEOUT_S`，12-14 起：11-16 有一批想了约 55 万 token，光这一步 23 分钟），排原文那一步用选的档；想到 13 万 token（`ask.WRITE_MAX_TOKENS`）还没写出一个字的，换成分批读那一档再要一次（`stats.lighter`）。某一批失败或超时了，其余几批照常往下做，页面上写明有一部分原文没读到，给「再整理一遍」；全部失败才算没做成。

走到哪一步记在 `llm_answers.stats.progress`（`{"stage": "reading", "done": 3, "total": 6}`，后面是 `arranging`、`checking`；去取财报的时候是 `{"stage": "fetching", "companies": ["某公司"]}`），页面写成一句话和一根条。做完以后 `stats` 另记 `expand_s`、`retrieve_s`、`read_s`（分批读）、`write_s`（挑和排）、`check_s`（从头看和核对）各用了多久，和 `usage`（各次调用的 token 加起来，含思考；接口报了才有）。时间几乎都花在思考上：Zhilin 11-09 定了问库保持最深的思考，别为提速调低。

`/articles/{id}?chunk={n}` 是一段原文的地址：文章页直接滚到正文里的那几段，并把它们标出来。正文里对不上的（比如引用的是图片里的字），才在顶上单独摘出那一段。

进程重启时没做完的标成中断（`status = error`），页面上有「再来一遍」。没有可用的 LLM 凭证、或者今天的次数满了时，说一句为什么，照样列出找到的原文，不存记录。

入口：搜索页（[search-page.md](search-page.md)）结果上面的「让 AI 读完，挑出讲得最透的几段」，和没搜时的五句现成问法；公司页「搜索某家公司」（带着这家公司去搜索页，几句现成的问法已经填好它）；作者页「问 AI：最近三个月的主要判断」（直接交，一个月没发文章的没有这个按钮，`article_ask.of_author`）；日汇总页「问 AI：这一天讲了什么」。时间轴上点某一天，进的是日汇总页（`/days/YYYY-MM-DD`，只含 `timeline: true` 的来源）：按作者列出这一天的文章，每篇一句摘要或正文里的一句实质内容。问过「这一天讲了什么」的，开头那几句放在最上面，点进去看挑出来的原文；读完以后这一天又收进来几篇的，旁边写着几篇，给「连新的一起再读」。没问过就给「问 AI」按钮，点了才调模型。按日期和范围认（`queries.day_answer`），比范围时不算飞书文库这类不进按天的来源。打开这一页不调模型；缺摘要的卡片在后台补，不挡住这一页，也不跑全库。

### 问库的几种问法

问到的上市公司库里没有财报的，先去官方网站取最近的年报和季报，十几秒到半分钟，再接着找原文，见 [filings.md](filings.md)「没收录的公司，问到时现取」。

交给 AI 的每一句都落到一种问法（`ask_forms.FORMS`）：点的是现成的问法、按天页或文章页上的按钮，就是那一种；自己打的、接口和 MCP 交来的一句话由 `ask_gather.recognise` 认。

| 问法（`form`） | 填什么（`slots`） | 题目 | 出来的是 |
| --- | --- | --- | --- |
| `explain` | `company` | 讲懂某公司这门生意 | 原文，照「钱从哪来、凭什么便宜或者贵、客人为什么留下、对手卡在哪、管理层和文化、什么会动摇它」排 |
| `compare` | `a`、`b` | 把甲和乙放在一起比 | 原文，两家同一件事挨着放 |
| `change` | `author`、`company` | 某作者对某公司的看法怎么变的 | 原文，按时间排，讲得出为什么变 |
| `debate` | `topic` | 关于某话题，几位作者在争什么 | 原文，争同一点的挨着放 |
| `critique` | `claim` | 帮我挑毛病：一段想法 | 原文，先放跟这句想法对不上的 |
| `free` | `question` | 读者自己打的问题 | 原文，照回答这个问题的道理排 |
| `day` | `day`（`2026-12-22`） | 2026 年 12 月 22 日讲了什么 | 原文，这一天讲同一件事的放一组 |
| `line`、`before`、`against` | `line`（文章里选中的一句） | 解释这句、以前也这么说吗、谁不同意这句 | 写在句子旁边的 100 到 220 字，要带 `article` |
| `here` | `question`，可以带 `beside`（正读到的那一段开头几十个字） | 读到一半问一句，只看这一篇 | 120 到 350 字，要带 `article` |

前五种在搜索页没搜的时候，是五句填好了例子的话，改一两个字就能问；在框里写成一模一样的一句（`ask_forms.match`），也按那种问法找。`day` 在日汇总页上用，表里最后两行在文章页上用，见下面「文章页的提问」。

接口：`POST /api/v1/ask` 带 `{"form": "explain", "slots": {"company": "开市客"}}`，题目由程序拼，不看 `question`。范围参数、模型、档位、每天的次数上限和自由提问一样；文章页的几种不选档位时用快答。填错了回 400，原因是中文。另外两个开关给调试用：

- `"preview": true` 只做检索，返回这种问法会交给模型的段落，不登记、不调模型、不占次数。改了找法先用它看。
- `"unlisted": true` 照常登记和做，只是不出现在「问过的」和文章页的旧问题里。试提示词用。

#### 读者看到的是原文

前七种交出来的是作者的原话：从读过的几百段里挑出讲得最透的几处，分几组按道理的先后排好。AI 写的只有最上面两三句（160 字以内，每句后面的小数字对应下面那一处）和几个小标题。

12-22 到 12-23 上午不是这样：`#456` 到 `#467` 让 AI 写成两三千字的文章，原话藏在画线的字后面。Zhilin 看了说：「问库出来的不应该是原文结果吗 怎么变成总结了 而且质量也很差」「你还是要给出对应的引用部分 而不是点进去一定是全文」。那一套试了七轮（列提纲、分节写、请没读过的读者读、逐句对原文），事实都对得上，读完还是讲不出道理：写的人手边有九万字，什么都想写进去。全部经过和当时的提示词在 `git show 0819ccb:docs/llm.md`。留下来还管用的几条：

- 一篇示例顶过十几条规矩（`ask_style.ARRANGE_EXAMPLE`）。示例里的公司、人、数字都是编的。
- 叫模型改「哪里不好」不管用，把具体哪一句、怎么不对指给它才管用。
- 资料自己会写错：一张图上单店收入写 2803 万美元，乘上 891 家店只有总收入的十分之一。

#### 怎么挑、怎么排

模块各管一段：`ask_forms.py`（题目、填空、各问法要挑什么、按什么先后）、`ask_style.py`（给模型的说明：`SIFT` 分批挑、`ARRANGE` 排、`RECHECK` 从头看，`WRITING` 只给文章页那几句短回答）、`ask_gather.py`（每种问法固定去找哪几方面）、`ask_picks.py`（各批挑出来的合成一队）、`ask_arrange.py`（照编号取原文、排成一页）、`ask_quotes.py` 和 `ask_numbers.py`（核对）、`ask_books.py`（公司自己的利润表）、`ask.py`（把这些串起来，调模型）。

1. **找**（`ask_gather`）。讲懂一家公司按十个方面各找一遍；比两家时两家各找一遍，谁也不挤掉谁；看法怎么变的先列出这位作者写过这家公司的全部文章，每篇至少有一段，不然会漏掉转折；争什么按作者轮流取；他以前也这么说吗、谁不同意，打分之前就去掉这篇自己和别处转载的同一句。这一天讲了什么，把这一天的几篇整篇给（最多占七成），再拿每一篇的摘要和要点去更早的文章里找，各取六段。讲懂和争什么另外单找一遍最近 300 天的（`RECENT_DAYS`）：只按相关度取，最近几个月的几篇会被十年的文章挤掉。英文原文有译文的换成中文的那一段。
2. **分批读，挑**。4 万字以内（`SINGLE_CALL_CHARS`）一次给完，再多就每 3.6 万字一批同时读，每批交回最该读的几条，最多 8 条（`ask_picks.PICKS`），写明它讲清楚了什么。讲懂一家公司的，另外叫它留着管理层、文化和短处：「讲懂开市客」#95 每批限 6 条、都挑满了，芒格讲「热狗不涨价」那段、杭州的开市客没有山姆多那段读到了却没挑。
3. **凑材料**（`ask_arrange.candidates`）。几批轮流取，争什么的按作者轮流取；挑出来的整段给，前后文各往外补一两块，一共不超过 6 万字（`ARRANGE_CHARS`）。给模型看的就是读者看得到的：网友说的话先去掉（`own_words`）。
4. **排**。资料按句编号，模型交回来的是 JSON：分几组、小标题、第几条资料的第几句到第几句、画线的是哪半句，和开头两三句。原文由程序照编号从库里取，模型改不了一个字。读不出来的，换分批读那一档再要一次。
5. **收拾**（`ask_arrange.settle`）。一处 40 到 420 字（英文按两倍半折算）：太长的从两头去，留着画线那半句；断在半句上、停在冒号上的补完整；从「所以」「它」「But」「This」开头的往前带，最多两句；和前面讲一样的话的去掉（字面像到 75%，数字不一样的不算）。最多 6 组、一组 4 处、一共 14 处，说明里要的比这少。财报表格的一行按 40 字算：页面上列名只在表头写一次，照抄下来的字数算，利润表停在费用那一行，减出来的利润在下一行。
6. **从头看一遍**（`RECHECK`）。给它排好的一页，每一处连同读者看不到的前后四句，叫它换掉读不懂的、跑题的、和另一处重复的，改对开头。改了什么记在 `stats.recheck`；没交回来的照排好的交，原因也在那里。12-23 晚上第一次真跑才看出来，这一步一次都没跑成：说明里没写「JSON」，DeepSeek 的 JSON 模式不收，半秒就退回 400。现在漏写的由 `llm.chat` 补上一句（`_says_json`）。真跑完先看 `stats.recheck` 里有没有 `why`。
7. **核对开头**（`_lead_checked`）。根据只算选中的那几处，读者看不见的不算。核不过的请模型改一遍，再不过就整句去掉，去掉的在 `stats.repair.removed`。漏标编号的补上最像的那一处。

排好以后的几步，程序自己出了错，交出错以前的那一页，不整条报错，原因在 `stats.unchecked`。一处也没挑出来的，写「库里没有谈到这件事。」，下面照样列搜到的原文。快答只读一次，没有第 2、6 步。

存在 `stats.arranged`：`{"lead": "……[1]。", "groups": [{"title", "cuts": [{"n", "text", "key"}]}]}`，开头那几句的编号是页面上的第几处，`n` 是第几条资料。接口和 MCP 的 `answer` 是同样的内容排成 Markdown（原文用 `>` 引着），编号是资料的编号。

**公司自己的利润表。** 收了财报的公司（`config/filings.yaml`），讲懂、对比、挑毛病三种问法一定带上它最近一份全年的利润表，比年报新的季报、中报再取一份，不用挑，也不占地方。有一组讲的道理要靠这笔账才立得住（利润是从会员费里来的），就从表里取挨着的几行，从收入到减出来的那个利润，放在那组最后，整页最多一处；开头写到金额也用表里的。认表靠行名，不靠哪家公司：一段里「收入」「销售成本」「所得税」「净利润」这类行认得出几样，行最齐的那张算；标题写着利润表、综合损益表的优先，又有一季又有全年的要全年的（`filings.accounts.statement`，12-23 拿 244 份真财报试，242 份找到了）。放进去的在 `citations` 里标着 `books`，写着是利润表还是主要数字。财报来源停用、读者只看某位作者、选了日期的，跟着范围走。

**财报在页面上怎么摆**见 [search-page.md](search-page.md)「公司财报的几行表格」。美股财报里〔〕中的中文是程序配的，摘的时候留着，核对的时候按英文原文（`filings.glossary.as_filed`）。

#### 核对的规则

开头那几句和文章页的短回答写完都按规则逐句核一遍，不靠模型（`citecheck.py`、`ask_quotes.review`）：

- 数字要在标的出处里找得到。漏了出处、别的资料里明明有的，当场补上编号。写法不一样、意思一样的算找到（`ask_numbers.same`）：省了「元」的价钱、「30 多」「近 7 万」和去了零头的、毛利率讲成每 100 元剩几元的、涨百分之几百讲成几倍的、单位写在表名和表头里的。
- 点名的作者、日期要和出处对得上；破折号、「不是……而是……」、没交代是谁的「有人认为」也挑出来。
- 说的季度、月份比标的出处还晚，又没写「预计」「计划」这类词的，挑出来：多半是把资料里的「上季度」「去年」换算错了一年。
- 原话在那一条资料里逐字找（不看空白、标点、全半角），换成库里的原字；编号标错的改对；哪一条都没有的不摆出来，退成 `[12]`。式子（`[算：65/0.1=650]`）由程序重算。

核不过的句子一次交给模型改一遍（`repair_messages`，思考强度同分批读），改完再核一次。改和核对都是一句一句换，断句在 `ask_quotes.sentences`：书名号、引号、括号里的句号和问号不断句。`stats` 里另有 `form`、`quotes`（原话几处照抄、几处换编号、几处去掉）、`check_s`。

#### 不上线就试提示词

`POST /api/v1/ask` 带 `"unlisted": true` 时可以再带一个 `trial`，站点要设了站长邮箱才准用，照常花钱。`unlisted` 的次数另算（`ASK_TRIAL_DAILY_LIMIT`，24 小时 40 次），不占读者的。

- `pick`、`arrange`、`recheck`：换掉分批挑、排、从头看那一步的系统提示词，每段最多 16000 字；`{title}`、`{wants}`、`{picks}`、`{order}` 会填好。`recheck` 给空字符串是不要那一步。
- `model`：排和看这两步换一个模型，`deepseek-flash`（平常用的）或 `deepseek-v4-pro`，分批读照旧用平常的。Pro 非高峰进 0.66、出 1.98 美元每百万 token，是平常的三四倍，出字慢一半多（12-23 看官网价格页和 Artificial Analysis），只拿来比一两次。换了模型的几步用掉的 token 单记在 `stats.writer_usage`。
- `reuse`：上一次试写的编号。接着用它找到的原文和分批读的结果，只重做排和看，省一半时间和费用。

`unlisted` 的回答在 `stats.work` 里留着底稿：题目后面附的几行、各批交回的原话、排的那一步交回来的原样。换了哪几段提示词记在 `stats.trial`。

### AI 整理的几页

问的地方在搜索页，见 [search-page.md](search-page.md)。路由在 `web/ask_pages.py`，那一块怎么拼在 `web/made.py`，模板 `_made.html`、`ask_made.html`。打开这几页不调用模型，花钱的只有提交问题和「再来一遍」「再整理一遍」。没有脚本也都能用：等着读完的那一页每 8 秒自己刷新。

| 地址 | 是什么 |
| --- | --- |
| `POST /ask` | 把问题交给 AI，登记好跳到 `/ask/{id}`。搜索页的脚本带 `X-Part: 1` 来交，只回最上面那一块，不离开搜索页；没交成的（次数满了、没有凭证）也只回那一块，写着为什么 |
| `/ask` | 转到 `/search`，参数照带（`form` 加 `slot_…` 把那一句先填好） |
| `/ask/{id}` | 还在读、没读成、一处也没挑出来：搜索页，最上面是进度或者原因，下面照样是搜到的原文。读完了：开头两三句，几组原文 |
| `/ask/{id}/part` | 最上面那一块，`search.js` 隔几秒取一次，响应头 `X-Answer-Status` 写着到哪一步 |
| `/ask/{id}/passages` | 读过的原文：挑出来的摆在前面，没挑的点开才展开。标「不相关」、补漏了的文章也在这里 |
| `/ask/past` | 问过的，一页 50 条 |

- **读完了怎么换过来**：还停在最上面的，直接换成 `/ask/{id}`；已经往下看原文的，正读着的那段不动，底下出一条「整理好了」，点了再过去。
- **同一个问题不重复花钱**：问题、范围、问法、做法版本（`ask_forms.VERSION`，改了提示词加一）都一样，30 天里读完过的（`ask.REUSE_DAYS`），搜同一句就直接看到，可以「再整理一遍」。只读了一部分的（快答）给「读完全部再整理一遍」。接口提问不走这条，每次都做。
- **还要几分钟**（`ask_wait.py`）按最近 15 次各步用时的中位数估，不够 5 次用写在代码里的默认值。
- **没做成的**，页面上写读者该做什么（`ask_wait.trouble`）：余额用完了、密钥要换、太忙了过几分钟再来。接口报错的原话留在 `llm_answers.error`，程序自己的错在 `stats.failure`。
- 引用的文章后来被隐藏、来源停用了，这一页整个收起，「问过的」里也不留开头那句。
- **以前写成文章的回答照样能看**（做法版本小于 `ask_forms.ARRANGED` 的），最上面写着哪天写的，给「换成挑出来的原文」。排版在 `ask_layout.py`、`ask_figures.py`（三种表画成图）、`ask_sources.py`（点开出处看到什么），样式 `static/ask.css`，脚本 `static/ask.js`；没有新回答会走到这里，除了 `ask_layout.beside`（文章页的短回答也用）。

### 文章页的提问（2026-12-23）

选中一句，旁边出三个按钮：解释这句、以前也这么说吗、谁不同意；选的字不到 8 个，只出「这是什么意思」。底下一直有一个框，读到哪问到哪。回答写在那一句旁边：屏幕宽 1160 以上在正文右边 300 宽的一栏里，窄的跟在那一段后面。以前右侧的问库面板（`article-chat.js`、`ask-chat.css`）12-23 换掉了，它的来历在提交 `141c17b` 的 `docs/sidebar-original-ask-2026-11-04.md`。

- 页面要的东西由 `web/article_ask.py` 查好：「问这篇」的几句，和这一篇上问过的（一条 `<li>` 一条，`data-line` 是选中的那句，`data-beside` 是问的时候正读到的那一段开头几十个字）。打开文章页不调模型。
- `static/article-ask.js` 用 `POST /api/v1/ask` 提问，隔 2.5 秒取一次 `/ask/{id}/note`，写完就停。问过的按那一句在正文里找位置摆回去，不看空白和标点前后的换行；正文改了、找不到那一句的，留在「问这篇」下面当链接。`/articles/{id}#a-{回答编号}` 直接打开那一条，「问过的」里点过去就是它。
- 同一句、同一个问法，这一页上已经有回答的，翻到那一条，不再问一遍。
- 没有脚本时，底下的框照常提交，只在这一篇里找；问过的是链接。
- 验收：`node tools/ask_pages_smoke.cjs`（`ASK_ONLY=文章页` 只跑这一块），版式另有 `tools/article_layout_smoke.cjs`。

## LLM 凭证（默认 Grok，可切 DeepSeek）

2026-11-10 起默认走 Grok OAuth，模型 `grok-4.7`。译制、问库（问库页、文章页的提问）、摘要、观点、论点、识图、双语抽验、夜间任务都进同一组调用（`researchlib.llm.chat`，译制是 `translate/llm.py` 的 `chat_json`）。改 `RESEARCH_LLM_PROVIDER` 再重启就换提供方，不用改代码。当前这家凭证不可用就直接报错，不会自动改走另一家。页面退化成只给检索结果，命令行退出码 2。

| `RESEARCH_LLM_PROVIDER` | 行为 |
| --- | --- |
| 不设、空、`grok`，以及不认识的值 | Grok OAuth |
| `deepseek` | DeepSeek，用 `DEEPSEEK_API_KEY`。`deepseek-legacy` 是同一个值的别名 |

正式环境从 11-10 晚起在宿主机 `.env` 里写着 `RESEARCH_LLM_PROVIDER=deepseek`（Zhilin：「都换成ds 先不用grok」），compose 原样传进容器，识图、译制、摘要、观点、打分、问库都走 DeepSeek，按量付费。换回 Grok 要他发话：把这一行改成 `grok` 或删掉（compose 默认 `grok`），再重启。

### Grok OAuth

译制、问库、摘要、观点、论点、识图、夜间任务都用 `data/secrets/xai-oauth.json`（容器内 `/data/secrets/xai-oauth.json`，`XAI_OAUTH_TOKEN_PATH` 可改）。文件权限 `0600`，容器里应用以 root 跑，能直接读；写回时属主按 `XAI_OAUTH_FILE_UID/GID`（compose 默认 0/0）。

登录一次（device-code，在自己的浏览器里用有 Grok 订阅的账号授权），之后 access token 过期前自动刷新；几个进程靠同目录的 `.lock` 轮流刷新同一份 refresh token，不要复制一份到别处用：

```bash
docker compose exec app research-xai-login login
docker compose exec app research-xai-login status
```

`logout` 删掉 token 文件，之后要重新登录。Hermes 的 `auth.json` 格式会被拒绝，不会写进去；version 1 格式的凭据（以前和 AIHOT 共用的那种）可以读写。这是照 AIHOT `providers/xai-oauth.ts` 移植的同一套应用 OAuth，不另接 API key、浏览器 cookie 或其他绕行。

强度写在 `researchlib/grok.py`，译制与问库、摘要、观点、论点、识图、样卡共用：

| 项 | 值 |
| --- | --- |
| 模型 | `grok-4.7`（`GROK_MODEL_ID`）。不读 `RESEARCH_LLM_MODEL` |
| `reasoning_effort` | `high`（`GROK_REASONING_EFFORT`）。不读 `RESEARCH_LLM_REASONING`；不是 `xhigh` |
| `fast` | 显式发 `"fast": false`，不开快速档；模型名里也不带 fast |
| 输出预算 | 至少 `128000`（`GROK_OUTPUT_FLOOR`）。推理和答案共用这笔预算 |
| 上下文 | `500000` token（`GROK_CONTEXT_TOKENS`）。`GET /v1/models/grok-4.7` 报的 `context_length` 就是这个数，请求里不另传更小上限 |

xAI 把过期的 OAuth access token 报成 401/403；遇到这种 403 会强制刷新一次再重试。没有订阅的 403 不触发刷新。

不传 `on_text` 的调用（识图、摘要、观点、译制）一次读完 JSON；传了 `on_text` 的（问库边写边显示）走流式 SSE，请求里带 `stream: true` 和 `stream_options.include_usage`，看到 `data: [DONE]` 才算成功，读到一半断了丢掉半截重发。最终答案在 `choices[0].message.content`；`reasoning_content` 里的思考过程不往页面上放。

### DeepSeek（显式切换）

设 `RESEARCH_LLM_PROVIDER=deepseek` 就用 `DEEPSEEK_API_KEY`。强度仍在 `researchlib/deepseek.py`（deepseek-flash / thinking / `max` / 输出至少 393216 / 上下文 1M）。问库、译制、识图、摘要、观点、论点、抽验走同一批入口，只是请求体换成 DeepSeek 的。改回 `grok` 或删掉这一行再重启，就回到 Grok。

### 问库按次选模型和思考强度

问库每问一次可以选哪一家、哪一档思考（`researchlib/ask_model.py`）：搜索页上收在「让 AI 读完」那个按钮下面（「读多少、用哪个模型」）（「DeepSeek，想得深」，第一项是默认），接口用 `model`、`effort`；文章页的提问不给选，用默认那家的快答。译制、识图、摘要、观点、论点不走这里，照旧用上面两节的全站强度。

- 不选就是默认：`RESEARCH_LLM_PROVIDER` 那一家，档位用 `ask_model.DEFAULT_EFFORT`（Grok `xhigh`、DeepSeek `max`）。问库保持最深思考是 Zhilin 11-09 定的，11-10 换 Grok 后又在卡片上确认了 `xhigh`，别为提速降回 `high`。快答没选档位时用低档（`ask_model.FAST_EFFORT`，Zhilin 12-19 定），菜单切到快答时档位跟着换成低，切回全读换回最高。
- 档位：Grok `low` / `medium` / `high` / `xhigh`（`grok.GROK_EFFORTS`，xAI 对 grok-4.7 报的全部档位），DeepSeek `low` / `high` / `max`。菜单上叫「低、中、高、最高」。
- 选了哪家就用 `ask_model.apply` 换出一份 `Settings`（`llm_provider`、`llm_base_url`、`llm_effort`）往下传，扩词、分批读、挑和排都用它；`llm.chat` 看到 `llm_effort` 才改请求里的 `reasoning_effort`，别的调用方不设这个字段。
- 选择记在 `llm_answers.stats.llm`（`{"provider", "effort"}`），登记时就写，进度和出错都不盖掉它；「再来一遍」「再整理一遍」沿用这一份。11-10 以前的回答没记，接口里 `llm` 是 `null`，页面上不写档位。
- 没有凭证的那一家不在菜单里（默认那家总在）。请求里点名了没凭证的那家，照常报「没有可用的 X 凭证」，只给召回的原文，不自动换另一家。填了不认识的 `model` / `effort`，JSON 接口回 400；没脚本时的表单按这一家的默认档兜底（换了模型、档位还是上一家的）。
- 浏览器里选过的记在本机：文章页是 `localStorage` 的 `research-ask-model`，搜索页是 `research-ask-choice`（读多少、用哪个模型；改过的下次露着）；没选过就跟着页面上的默认走。
- 还有「读多少」（`depth`，11-27）：默认「全读」（`full`），后台取最多 240 段、分批读完再挑；「快答」（`fast`，页面上写「只读最相关的」）只取最相关的、一次请求读得完的那些（`retrieval.BUDGETS["fast"]`：40 段、正文 2.6 万字，加前后文不超过 4 万字），不分批，排好也不从头看第二遍。只问一篇时，3 万字以内整篇读（和全读读到的一样），更长的按问题在这篇里挑段落、附章节目录。慢在分批读：#32（Costco 的商业模式）六批同时读，最慢的一批想了 23 分钟，写回答只用了 3 分钟；快答省的是分批读这一步，再加上默认低档。代价是覆盖面：#31 的回答引了 240 段里的 87 段，#32 引了 111 段，快答最多读 40 段。
- 快答记在 `stats.llm.depth`（全读不写这个字段，以前的回答都是全读），接口的档位后面带「快答」。页面底下写着读了几段，给「读完全部再整理一遍」：同一个问题、同一个范围按全读另起一条（另算一次提问），读者自己选过的思考档位照旧，快答默认的低档换回全读的默认；只问一篇、整篇都读了的（`stats.read_all`）不给。12-15 在 Mac mini 上用 DeepSeek 量过（泡泡玛特海外、拼多多 Temu 关税各一题）：`max` 从提问到写完 134、119 秒，`low` 61、47 秒。时间几乎都花在思考上，第一个字只比写完早 7、8 秒。`max` 一次输出约 2.7 万 token，`low` 约 0.9 万，按非高峰价约 2 美分和不到 1 美分。`low` 的回答短约三成，质量没有比过。
- 费用：DeepSeek 按量计费，`max` 11-09 实测一次 0.14～0.29 美元；Grok OAuth 走订阅。全站每天 30 次的上限（`ASK_DAILY_LIMIT`）照样管着，最坏一天约 9 美元。网站进程里两家共用同一个并发上限（`llm._slot`，按进程算；命令行的译制、识图是另外的进程，各算各的）。

### 变量

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `RESEARCH_LLM_PROVIDER` | `grok` | `grok` 或 `deepseek`。`deepseek-legacy` 等同 `deepseek`。不认识的值按 grok |
| `DEEPSEEK_API_KEY` | 空 | `RESEARCH_LLM_PROVIDER=deepseek` 时必填，缺了直接报错 |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com` | 不另加 `/v1` |
| `DEEPSEEK_MODEL` | `deepseek-flash` | V4.1-Flash |
| `DEEPSEEK_REASONING_EFFORT` | `max` | `low` / `high` / `max` |
| `DEEPSEEK_MAX_TOKENS` / `LLM_MAX_TOKENS` | 不设则用 `393216` | 只能把输出预算抬得更高，设得更低也会回到 `393216` |
| `XAI_OAUTH_TOKEN_PATH` | `/data/secrets/xai-oauth.json`（compose） | 仅 Grok |
| `XAI_OAUTH_FILE_UID` / `XAI_OAUTH_FILE_GID` | `0` / `0` | 仅 Grok，写回后的文件属主 |
| `XAI_MAX_TOKENS` | 不设则用 `128000` | 仅 Grok，只能抬高 |
| `XAI_BASE_URL` | `https://api.x.ai/v1` | 仅 Grok |
| `LLM_LONG_TIMEOUT_MS` | `1500000` | 译制和问库共用的长超时，默认 25 分钟 |
| `RESEARCH_LLM_TIMEOUT` | 不设 | 秒。比上面的长超时更短时会被抬到同一条，不能单独把问库调弱 |
| `RESEARCH_LLM_CONCURRENCY` | `8` | 同一个进程里同时在跑的 LLM 请求数，没有低硬顶。问库写回答、摘要、观点、论点、识图按它限流；`research-ocr` 按它几张图一起认；`research-translate --workers` 超过它就按它算（另外每个 worker 占一条数据库连接，`--workers` 本身最多 16） |
| `GROK_MAX_CONCURRENCY` | 不设 | 可选上限。设了才把上面那个数往下夹；不设就不夹 |
| `LLM_RETRY_DELAYS` | 不设则 `2,5,15,30` | 429、5xx、连接被重置的退避间隔（秒，逗号分隔，最多 6 档）。接口给了 `Retry-After` 就按它来（最多一分钟） |
| `ASK_DAILY_LIMIT` | `30` | 全站最近 24 小时最多登记几次问库，0 不限。见上面「给 AI 的接口」 |
| `ASK_RUNNING_LIMIT` | `4` | 全站同时在整合（含排队）的问库最多几个，0 不限 |
| `ASK_NOTE_DAILY_LIMIT` | `100` | 文章页上选中一句来问的（`line`、`before`、`against`、`here`）另算次数，最近 24 小时最多几次，0 不限。一次不到一美分，也另有两路写，不排在整篇的后面 |
| `ASK_TRIAL_DAILY_LIMIT` | `40` | 维护时试写的（`unlisted`）另算次数，最近 24 小时最多几次，0 不限。调一晚写法用掉 29 次，最坏一天约 4 美元。见上面「不上线就试提示词」 |
| `ASK_MAP_EFFORT` | `high` | 问库分批摘录用的思考强度，只往低换：选了 max 的摘录用 high，选了 low 的照旧 low；写回答那一步不受影响。空串或那一家没有这一档就不换 |
| `ASK_MAP_MAX_TOKENS` | `32768` | 分批摘录一次最多输出多少 token（含思考）。正文被思考挤空时自己加一次额度（到 65536）再要；还空就按这一批读取失败。0 不设 |
| `ASK_MAP_TIMEOUT_S` | `180` | 一批摘录从开始读算起最多等几秒，到点没交回的按读取失败处理，回答里照常写明哪批没读到。那次请求不会被掐断，在后台跑到 token 上限为止（钱照花、结果不用）。0 不设 |
| `ASK_MAP_WORKERS` | `6` | 问库分批读资料时几批同时读，这几路不占上面那份上限。以前经 mini 的 en1 转发时 4 路并发常断 TLS，默认 2 路；11-08 起识图在同一台机器上 20～40 路同时认没有失败，断线也会自己重发 |

429、5xx、连接被重置、流读到一半的 TLS EOF 按 2、5、15、30 秒退避重试（`LLM_RETRY_DELAYS` 可改；接口给了 `Retry-After` 就按它，最多等一分钟）。每一次 429 打一行 `rate-limit event=429 provider=… caller=chat|translate attempt=… wait_s=… retry_after=0|1 exhausted=0|1`，重试后成功的也记。容器日志里数这一行就是 429 次数。超时不重试：一次已经等了很久。译制和问库用同一组间隔。凭证不可用或连续失败 3 次，首页顶上提示一行，写明是 DeepSeek 还是 Grok（见 [backup.md](backup.md)「出问题才提示」）。

译制和识图打的是同一份账号额度。两个进程同时跑（一个 `research-translate`、一个 `research-ocr`）时，请求数是两边的 `RESEARCH_LLM_CONCURRENCY` 相加。要一起跑，把这个数设成你能接受的单进程上限，或错开跑。

已经译完的文章（`article_translations.complete` 且 `content_hash` 对得上原文）不因为换了提供方重译。没译完的留在待译队列，下次接着补，回执里没变的段复用。识图全库 `--redo` 只认 `prompt_version` 比第 3 版旧的图，按第 3 版认过的不因为 engine 从 `deepseek-flash-vision` 改成 `grok-4.7-vision` 再付一次钱。

上线后核对 Grok 这条路（不写库）：

```bash
docker compose exec app research-xai-login status
docker compose exec app research-grok-smoke --check
```

`--check` 应打印 `provider` 为 `grok`、`model` 为 `grok-4.7`、`reasoning_effort` 为 `high`、`fast` 为 false，并有一条短回答。当前提供方不是 grok 时这条命令退出码 2。

### 在宿主机上核对问库真的召回到了、并且调了模型

问库先检索。检索是空的就直接回「范围内没有召回到任何段落」，**不会调 Grok**。这和用哪家模型无关（#294 没改 `retrieval.py`）。页面和下面这条接口是同一条路。应用已经在听 `127.0.0.1:8088` 时，在 Mac mini 上：

```bash
# 只问这篇。article 是文章 id。
curl -sS -X POST http://127.0.0.1:8088/api/v1/ask \
  -H 'Content-Type: application/json' \
  -d '{"question":"概括这篇文章的核心论点和作者给出的机制，提到了哪些公司，每条带出处。","article":"20544","wait":false}'

# 整个资料库。
curl -sS -X POST http://127.0.0.1:8088/api/v1/ask \
  -H 'Content-Type: application/json' \
  -d '{"question":"方伟如何看海底捞的供应链、差异化与成本效率？","wait":false}'
```

返回里 `citations` 不是空数组，才说明召回到了。`id` 有数字就表示已经交给模型；再看状态：

```bash
curl -sS http://127.0.0.1:8088/api/v1/answers/这里换成返回的id
```

`status` 从 `running` 变成 `done`，`model` 里有 `grok-4.7`，才是 Grok 被调用了。`wait:true` 会在这一次请求里等完（一篇要几分钟）。

只问这篇仍返回 0 段时，先看这篇文章为什么没进检索（隐藏、读者帖、评论壳，或段落块全是对不上原文的旧译文）。在库里：

```bash
docker compose exec -T db psql -U research -d research -c "
SELECT a.id, a.source_id, a.title,
       coalesce(a.raw_meta->>'hidden','') AS hidden,
       coalesce(a.raw_meta->>'poster_role','') AS role,
       count(c.*) FILTER (WHERE c.lang <> 'zh') AS original_chunks
FROM articles a
LEFT JOIN article_chunks c ON c.article_id = a.id
WHERE a.id IN (20544, 23982)
GROUP BY a.id;"
```

`original_chunks` 大于 0、`hidden` 和 `role` 都空、来源又是启用的，上面的 `curl` 就应该召回到段落。自己用 `python -c` 调 `retrieve` 时，范围里的 `source_ids` 必须是已启用来源（空列表会让任何文章都匹配不上），连接要用 `researchlib.db.prepare`（里面会设 zhparser）。不要用没设切词参数的裸连接，全文条件会对不上已经建好的索引，整库召回都是 0。

## 摘要

摘要进 `article_digests`，和问库共用同一份 LLM 凭证。提示只要求导读，不写投资建议、该不该买、目标价或仓位。要点先写判断，再写作者给出的机制；数字只在支撑判断时引用；原文谈到风险、推翻条件或验证指标才写，没谈到就不写。提示词改了就把 `digest.PROMPT_VERSION` 加一，旧摘要照常显示，夜间任务或手动跑 `research-digest` 时按新版重写（没有摘要的排在只是版本旧了的前面）。

只有命令行这一条写入路径：

- 抓取脚本抓完就补这一来源的（方伟公众号 20 篇、方伟星球 30 篇、孤独进化体 5 篇、晚点LatePost 10 篇），夜间任务每晚补 80 篇（`scripts/nightly.sh` 的 `DIGEST_LIMIT`），`research-digest` 可以手动补一批。

### 回填要花多少模型钱

`research-llm-estimate` 不调用模型。它按正文长度估算摘要和判断的输入 token（1 个字按 1 个 token，是上沿；摘要提示词用现在的 `digest.PROMPT`，正文超过 64000 字只送节选），输出用下面「一次补完积压」的规划区间，每次 4,000 到 10,000 token（含思考，不是这次实测）。单价就是这里写的：DeepSeek 非高峰每百万 token 进 0.15、出 0.60 美元，高峰翻倍。Grok OAuth 走订阅，token 照样算，不换算成美元。当前提供方看 `RESEARCH_LLM_PROVIDER`（正式环境是 DeepSeek `deepseek-flash`）。

列表还没有正文时，每篇按 6700 字假设（方伟公众号抽样的量级），输出里会标明。有归档或已经导入就按实际字数。判断在导入并算出公司提及之前只给上沿（按每篇都深入提到公司）；导入之后按摘要和判断任务的回执盘点，已经抽好的跳过，过期或只读了开头的仍要算。短正文配有图片文字时也按队列口径算。判断调用数按整篇字数和判断任务的自适应窗口粗估，实际可能按换行切开、筛选和拼接命中段落，夜数按篇数额度估，不含其他来源的积压。译制只对英文，论点按公司且夜间默认关，识图默认关。段落机制分默认每晚最多 200 篇（`MECHANISM_LIMIT`），费用另计。导入后 `research-mechanism --source latepost --limit 0` 能免费清点，可结合相同模型的校准用量估费。

导入本身不跑这个估算，也不会因此调模型。导入之后夜间才会按每晚 80 篇摘要、60 篇判断的上限接着做。见 [ingest.md](ingest.md)「晚点LatePost」。

- 网页不触发。还没有摘要的卡片用正文里第一段实质内容，并跳过 sn、点赞、时间戳；新文章的摘要最迟第二天早上有。`research-web` 启动、容器拉起和部署都不会跑全库。

### 网页不触发花钱的任务

11-14 以前有三条网页后台队列：打开首页、作者、按天、检索、公司、文章页时把卡片里缺摘要或要重写的排进后台线程（等着的最多 40 篇）；打开公司页给这家公司排 20 篇判断（最多 60 篇）；`RESEARCH_THESES_AUTO=1` 时公司页还排论点。三条都没有每天的上限、不避开 DeepSeek 高峰价，网站不登录、`robots.txt` 是 `Allow: /`，人和爬虫每开一页都能把队列排满（估一天最多 7 到 15 美元，没实测）。更要紧的是以后：`PROMPT_VERSION` 加一或别名规则一改，全库几千篇变成待整理，就会在没人同意的情况下被页面访问补完，绕开「先在 PR 里写出篇数和费用，等 Zhilin 同意」。11-13 全栈审核报了这一条（V5），Zhilin 11-14 选了删掉：摘要、判断、论点只有 `research-digest`、`research-views`、`research-theses` 这三条命令能写，由抓取脚本、夜间任务和手动跑。问库照旧由网页触发，它有全站每天的上限（`ASK_DAILY_LIMIT`）。

跟着没了的：网页队列占到锁以后不重查、积压在跑时同一篇付两次钱（V6）；后台线程在数据库连接断掉时退出、之后再也不排（B6）；网页队列遇到余额不足一篇篇记失败（V12 后半）。`RESEARCH_THESES_AUTO` 这个环境变量不再认，`.env` 里留着也没有影响。

知识星球的读者帖（`poster_role` 是 `guest`）和标题是「「图片」 评论（N）」的评论壳网站上哪儿都不展示，`research-digest`、`research-views` 和夜间任务不给它们写摘要、抽观点，库里已有的观点也不进公司页时间线和论点。

正文加图片里的字，汉字、字母、数字不到 20 个（`digest.MIN_DIGEST_CHARS`）的不写摘要。星球上只有「这是好文章」「下图」一句、字都在截图里的帖，抓下来时还没识图，以前照样写了摘要，模型只能写「正文只有一句，无法归纳」，挂在首页卡片上；现在等识图写上字（识图会把短正文排进摘要的队）再写。以前写下的这种摘要留在库里，`digests_for` 不返回，卡片、文章页、接口都不显示。

```bash
docker compose exec app research-digest --limit 50
docker compose exec app research-digest --source fangwei-mp --limit 200
# 识图重认以后：只重写已有摘要、写摘要时的图片字和现在不一样的短帖。夜间任务不要加
docker compose exec app research-digest --ocr-changed --limit 2000
# 一次补一大批：16 篇同时写，避开 DeepSeek 高峰价（先报篇数和费用，等 Zhilin 同意）
docker compose exec -T -e RESEARCH_LLM_CONCURRENCY=16 app research-digest --ocr-changed --limit 2000 --workers 16 --off-peak
```

`--workers N`、`--off-peak` 和 `research-views` 是同一套（`researchlib/llm_batch.py`，见下面「一次补完积压」）：每篇先占一把 advisory lock（`digest.LOCK_NAME`），同一进程的几个 worker、同时开着的几个 `research-digest`（包括夜间和抓取脚本里那几个）都不会写同一篇；每篇印一行「摘要 86 字，要点 4 条 · 进 … 出 … token，用时 …」，最后一行带合计；余额不足（402）、鉴权被拒整批停、退出码 2。不加这两个参数时和以前一样一篇一篇写。

只处理没有摘要、正文改过、提示词版本旧了、或当时只读了长文开头的文章，从新到旧。卡片优先显示摘要和最多两条要点。JSON 接口的 `summary` / `digest` 字段也有。文章页本身只放标题和正文。摘要只作导读，以原文为准。

### 长文读哪些

以前摘要只给模型正文前 1.2 万字、观点只给前 3 万字，长文的结论和估值常在后半段，后半段才谈到的公司会被记成「没下判断」。现在（`src/researchlib/excerpt.py`）：

- 摘要：全文不超过 6.4 万字（和问库一次读的量一样）就给全文；更长的取开头（四成）、结尾（两成）和每一节的第一块，剩下的名额从中间均匀补，按原文顺序拼起来，跳过的地方用省略号隔开，并告诉模型这是删节过的。
- 观点：全文不超过 1.2 万字就给全文；更长的只给提到这几家公司的段落（和它后面一段），加上开头两段和最后一段，按原文顺序切成几块分别问，再合成一条。选中的段落都读到（11-14 起）：平常一块 1.2 万字、最多 6 块，装不下就把每块放大（最大 3 万字），再装不下就多切几块；比一块还长的一段（整篇的图片文字常这样）按长度切开。以前装满 6 块就不再读，7 万字上下、通篇谈这家公司的长文后三分之一连同结论都没读，行里却和读全了的一样；一块里只有一段、超过 3 万字的，这一段被换成按公司重选的片段。`company_views.reader` 记是哪一版读法（迁移 037，旧行是 1、现在是 2），旧读法真丢了段落的用 `research-views --truncated` 重抽，见「一次补完积压」。

以前只读了开头写出来的摘要和观点（迁移时按正文长度标出 `head_only`）照常显示，被看到时、夜间任务里按新的读法重写。

### 失败了怎么办

摘要、观点、论点的调用失败了记进 `llm_failures`：失败 n 次就隔 n 天再试（最多一周），期间批量任务跳过它，免得接口抽风的那几篇每晚都重新花一次推理。写成功就清掉。模型答了、写库或读回答时出别的错（字段类型不对、NUL 写不进库）也只记这一篇、接着做下一篇，数据库连接断了才整批停；失败那几篇已经花掉的用量照样进合计，接口没报用量的篇数在合计行里单说（审核 V9、R7、V12）。整理一篇时按现在的排版重写图片文字以后先提交，再去等模型，不让这篇的行锁占到模型答完（审核 V10）。批量命令（`research-digest`、`research-views`、`research-theses`）个别失败照常跑完，退出码 0；没有可用的 LLM 凭证时退出码 2（`research-views`、`research-digest` 遇到余额不足、鉴权被拒也整批停、退出码 2；连着几篇限流、5xx、断网就暂停、退出码 3，这几篇不记失败，见「一次补完积压」）。不会在两个提供方之间自动切换。

「JSON 解析失败」（12-08 起）：摘要、观点、论点、段落打分都要模型只交回一个 JSON 对象。以前请求里没要求 JSON 格式，正文里带英文双引号（`"护城河"`）时模型常不转义，夜间摘要每晚 80 篇里约 8 篇因此失败（11-26 起记的「失败 8 篇」就是它；日志里 10 月底到 12 月初共 130 行，124 行是 `Expecting ','`，6 行是对象后面又写了一段的 `Extra data`）。#427 让 DeepSeek 的请求带 `response_format: json_object`（`llm.chat(..., json_object=True)`，译制一直这样带），解析只读第一个完整的对象（`llm.first_json_object`）。上线后 12-09 那晚摘要照样失败 10 篇，全是 `Expecting ','`：思考模式下带了这个参数，模型还是在字符串里写不转义的英文引号。所以解析时再补一步：报 `Expecting ',' delimiter` 时把出错位置前面最近的那个引号转义了再读，最多补 40 次（`llm.QUOTE_REPAIRS`），引号照原样留在字里；括号没配上这类真坏了的照常报失败。参数留着，不碍事。Grok 那边不带，照旧。

## 观点时间线

被深入谈到的公司，公司页上都有作者的判断（库表和代码里叫观点 `company_views`，页面 11-11 起叫「判断」，字段 `mechanism` 叫「理由」、`metrics` 叫「要盯的指标」，首页「最近观点」没改名；不限 `config/portfolio.yaml`）：每篇深入谈到它的文章抽一条作者对这家公司的判断。

公司页 11-11 改成三页（`researchlib/company_brief.py`，只计数和排版，不调模型）：

- **概览**（默认）：「现在怎么看」每位作者一张卡，按月的态度图（看好向上、看淡向下、两面和中性合成中间灰色一段）、各态度条数、最近三条判断；判断不到 3 条的作者只占一行，带日期的判断不到 3 条的不画图。下面是「主要论点」。
- **判断**（`?tab=views`）：一条一行，按月分组，40 条一页，点开看理由、风险、推翻条件、要盯的指标和原句。按作者（`author=`）、态度（`stance=positive|mixed|negative|neutral`）、论点（`thesis=t1`）筛。
- **文章**（`?tab=articles`）：按月提及图、「谁在谈」、按提及深度筛的文章列表（`depth=`、`page=`）。

一条判断都没有的公司只有文章这一页。没写 `tab` 的旧链接按参数认：带 `views`、`thesis`、`stance`、`vpage` 的去判断（`views=t1` 当作 `thesis=t1`），带 `depth`、`page` 的去文章，只带 `author` 的去判断。公司列表按最近一条判断的日期排，每行是近 12 个自然月的态度小图、全期看好 / 两面 / 看淡 / 中性条数和最近一条判断（`views.list_marks`）。

- 每条：作者的判断、作者给出的机制、态度（看好 / 看淡 / 两面 / 中性）。风险、推翻条件、要盯的验证指标只在原文谈到时才有，没谈到就空着。
- 原句逐字核对过（只比汉字、字母、数字）才显示，并链到它所在的段落；对不上就不显示，免得把模型的转述当成原话。
- 判断或态度为空白的行不进时间线，也不进论点。那是「没下判断」的缓存，避免反复问模型。确认是抽漏了，用 `--company 某公司 --refresh-blank` 删掉这家公司的空白行和「论证不在这家公司」（`about` 为假）的缓存再抽，要和 `--company` 一起用，会重新付钱；夜间任务不要加这个参数。模型回的公司名和指定的差一点（带括注、写英文名、多了空格）按公司表的英文名、代码、别名归一再认；有判断的键对不上任何一家、又有指定的公司没回到时，这一篇记失败、隔几天再问，不记成「论证不在这家公司」（审核 V8，以前这种都永久记成 `about` 为假）。
- 「风险与反方」（有风险或推翻条件、或态度是看淡、两面）和「态度变化」（同一位作者从看好变成看淡、或反过来；中性、两面不算信号）两个筛选 11-11 起页面上不放了，接口还认（`views=risk`、`views=change`）：全站六成判断都算「风险与反方」，筛不出东西；「态度变化」比的是同一位作者相邻两条判断，两条常常说的是两件事。
- 一篇文章里深入谈到的几家公司一次整理，不为每家公司各问一次模型。按正文 `content_hash` 和 `views.PROMPT_VERSION` 缓存，正文或提示词变了才重抽。

只有命令行这一条写入路径，和摘要一样：夜间任务每晚补一批；也可以手动批量补（积压多时几篇同时整理，见下面「一次补完积压」）。打开公司页只数「还有 N 篇没整理出判断」，不排队（11-14 起，见上面「网页不触发花钱的任务」）：

```bash
docker compose exec app research-views                       # 全部被深入谈到的公司，最多 100 篇
docker compose exec app research-views --company 泡泡玛特 --limit 300
docker compose exec app research-views --company 贵州茅台 --refresh-blank
# 有提及但没有可用观点的都补（标题级命中、空白缓存、去重后留下的主版本）。夜间任务不要加 --gap
docker compose exec app research-views --gap --company 贵州茅台 --company 泡泡玛特 --limit 800
docker compose exec app research-views --gap --source fangwei-zsxq --limit 400
docker compose exec app research-views --articles 1408,1324,8636,350,11583,13516,2052,11299
# 识图重认以后：只重抽已有观点、抽的时候的图片字和现在不一样的。不和 --gap、--articles 一起用；夜间任务不要加
docker compose exec app research-views --ocr-changed --limit 2000
# 11-14 以前长文只读了一部分的判断重抽（旧读法装满 6 块就不再读）。--limit 0 只报篇数、字数和要问几次，不调模型
docker compose exec app research-views --truncated --limit 0
```

网站上不显示的文章不排队、不整理：星球读者帖、「图片」评论壳，还有按来源字数门槛隐藏的短帖（`raw_meta.hidden`，Stratechery 游客版只有半截的每日更新、「This Week in Stratechery」）。时间线本来就不收它们，以前却照样排进队列花钱，公司页「还有 N 篇没整理」也算着它们（11-13 全栈审核查出来的）。排进队列以后才被隐藏的，轮到它时跳过、不问模型；`--articles` 点名的也跳过。

### 公司页上不调模型的几块（2026-12-20）

#430 加、#431 和 #440 改，都只查表和计数（`company_brief.py`、`web/queries.py`、`views.py`）：

- **按框架搜**：商业模式、护城河、成本结构、管理层、风险、估值六个词（`FRAMEWORK`），点了去搜索页，只搜这家公司。
- **作者卡片**：最近两条判断，加近 12 个月里讲机制的两条（`RECENT_LEAD`、`MECHANISM_LEAD`、`MECHANISM_MONTHS`）。
- **可能错在哪、该盯什么**（`doubts`）：把各条判断里的推翻条件、风险、看淡的判断、要盯的指标归到公司一级。字面一样的才合并；带数字的指标是作者引用的数，单独收着。
- **判断页「只看讲机制的」**（`mech=1`）：篇数跟着当前选的作者、态度走。
- **文章页「先读这几篇」**（`queries.company_reading`、`reading_list`）：标题或全文在讲这家公司、正文 1,500 字以上的文章，按「写着这家公司、又是 2 分」的段落数排。每个来源先取前两篇再截 40 篇，页面上每位作者最多两篇、一共六篇。先截再分来源时，苹果的前 40 篇全是 Stratechery。按整篇的 2 分段落数排也不行：上千段的汇编放到哪家公司都排第一。

「讲机制的」指判断的原句所在那一段打了 2 分（`chunk_mechanism`，见 [retrieval.md](retrieval.md)「段落讲没讲机制」；`views._MECHANISM_JOINS`）。英文原文块不打分，按位置换到译文里同一处的一两块，对不上算不知道。以前拿全篇最高分顶，苹果 1,301 条判断里标了 907 条，Thompson 的 794 条里标了 692 条，筛不出东西。

时间线每次打开都现算，加步骤之前先拿苹果、谷歌量一遍（`tools/quality_eval/company_page_timing.py`，在 app 容器里跑）。11-14 以前逐条两两比找转贴，717 条判断要 6 秒，1,218 条要 27.6 秒，网站只有一个进程，别的页面也跟着等。

### 一次补完积压（2026-11-11）

夜间任务每晚最多整理 60 篇（`VIEWS_LIMIT`），按发布时间从新往旧（11-14 以前打开公司页还会给这家公司排 20 篇，后台一篇一篇整理）。11-11 从线上接口数：深入谈到公司的文章 5,517 篇，一条判断都没有的 4,411 篇。2025-12 以后发布的每月只有一到两成没有判断，是整理过、文章里没下判断的；更早的七八成没有判断，是还没轮到。还没整理的约 4,200 篇：Stratechery 约 1,880、方伟星球约 1,500、方伟公众号约 480、林文丰飞书约 460（没有日期，排在最后）、乘风破浪约 170。照每晚 60 篇要两个半月，谷歌这类靠 Stratechery 旧文的公司排在后半段。

`research-views --workers N` 几篇同时整理（跑法在 `researchlib/llm_batch.py`，`research-digest` 用的是同一套，只是锁名和失败类别不同）：每个 worker 一条数据库连接，每篇先占一把 Postgres advisory lock（`views.LOCK_NAME`），同一进程的几个 worker、同时开着的几个 `research-views`（包括夜间那一个）都不会整理同一篇，占不到锁的那篇跳过。`--workers` 超过 `RESEARCH_LLM_CONCURRENCY`（默认 8）的部分不起作用，命令会说一声，要开满在命令前加 `-e RESEARCH_LLM_CONCURRENCY=16`。`--off-peak`：走 DeepSeek 时北京时间工作日 9 到 12 点、14 到 18 点不开新的一篇，过了接着整理，手上的那篇照常整理完。

每篇印一行，最后印合计，拿合计的 token 算实际花的钱（DeepSeek 非高峰价每百万 token 进 0.15、出 0.60 美元，思考算在出里）：

```
24046 搜索收入 = 总查询量 × 有商业价值的查询占比：2 家公司，下了判断 1 家 · 进 3,210 出 6,540（其中思考 6,120） token，用时 42 秒
待整理 4200 篇，整理 4188 篇，失败 12 篇 · 合计进 … 出 …（其中思考 …） token，用时 13 小时 20 分
```

余额不足（402）、鉴权被拒（401、403）、没有凭证时整批停，退出码 2，不把剩下的一篇篇记成失败（记了要各自冷却好几天）；充值后再跑同一条，整理过的不会重来。模型没按格式回答这类单篇的错照旧只记这一篇，隔几天再试。

限流（429）、5xx、连不上、超时（`llm.chat` 每篇已经隔 2、5、15、30 秒重试过还不行，`llm_batch.transient`）先不记：连着 3 篇（`llm_batch.PAUSE_AFTER`，几个 worker 合起来按完成的先后算）都这样就整批暂停、退出码 3，这几篇一篇都不记失败；中间有一篇有了结果（成功，或者模型答了但答得不对），说明接口是通的，前面那几篇才照常记失败。以前断网、限流时队列被逐篇记成失败、各自冷却几天，退出码还是 0，外面的循环当成跑完了就此结束（11-13 全栈审核查出来的）。暂停以后外面的循环过 5 分钟再跑同一条。夜间任务里这一步记成失败，`research-status` 报出来。Ctrl-C 一次是手上的几篇整理完就退，再按一次立刻退。

估算（没实测过思考用量，跑完前 100 篇按合计校准）：抽样每个来源 24 篇量长度，Stratechery 平均 1.7 万字符、切 1.9 块，林文丰飞书平均 5 万字符、切 2.6 块，方伟公众号 6,700 字一块，星球短帖约 1,000 字一块，合计约 6,900 次调用、输入约 2,500 万 token；每次思考加回答按 4,000 到 10,000 token 算（识图一张实测 10,764），非高峰价 20 到 50 美元，高峰价翻倍。一次调用按 2 分钟算，一篇一篇要连跑约 10 天，16 路约 14 小时。

Mac mini 上（Zhilin 11-11 在卡片上选了全部补完；外面一层循环是为了合并上线把容器换掉以后自己接着整理）：

```bash
cd ~/research
nohup bash -c 'until docker compose exec -T -e RESEARCH_LLM_CONCURRENCY=16 app research-views --limit 6000 --workers 16 --off-peak; do [ $? -eq 2 ] && break; sleep 300; done' < /dev/null >> ~/views-backlog.log 2>&1 &
```

- 进度看 `~/views-backlog.log`。跑完（退出码 0）或者整批停下（退出码 2）循环就退出；容器被换掉、命令被打断、接口连着不通暂停（退出码 3）时隔 5 分钟重开，整理过的跳过。自动上线不等它（`scripts/deploy.sh` 只等译制和识图）：上线时手上那几篇白问一次，每篇约一美分。
- 只想补近两年的：把 `--limit 6000` 换成 `--limit 1900`。队列按发布时间从新往旧排，前 1,900 篇大约到 2024 年 12 月。
- 要停：Mac 上 `pkill -f 'research-views --limit'` 停外层循环和它开的 docker 客户端，再 `docker compose restart app` 停容器里在整理的（网站停几秒）。

识图补完（`--tall`、`--rejoin`、`research-rebuild-chunks --ocr`，见 [ocr.md](ocr.md)）以后图片字变了的短帖也要重写摘要、重抽判断（11-11 数：摘要 462 篇、判断 448 篇，约 5 到 10 美元，Zhilin 已经同意）。和积压串成一条，一步跑完（或整批停下）才跑下一步，每一步各自在容器被换掉以后重开：

```bash
cd ~/research
nohup bash -c '
step() { until docker compose exec -T -e RESEARCH_LLM_CONCURRENCY=16 app "$@" --workers 16 --off-peak; do [ $? -eq 2 ] && exit 2; sleep 300; done; }
step research-views --ocr-changed --limit 2000
step research-digest --ocr-changed --limit 2000
step research-views --limit 6000
' < /dev/null >> ~/views-backlog.log 2>&1 &
```

最后一行是积压（约 4,200 篇，20 到 50 美元，Zhilin 11-11 选了全部补完）；只跑积压用上面那一条。要停：`pkill -f 'ocr-changed|research-views --limit'`，再 `docker compose restart app`。

长文读全（迁移 037）上线以后，旧读法丢了段落的判断要重抽一遍。这是另一批花钱的调用：先跑第一条报篇数和要问几次（不调模型），把篇数和估的费用告诉 Zhilin，他同意了再跑第二条：

```bash
docker compose exec -T app research-views --truncated --limit 0
nohup bash -c 'until docker compose exec -T -e RESEARCH_LLM_CONCURRENCY=16 app research-views --truncated --limit 2000 --workers 16 --off-peak; do [ $? -eq 2 ] && break; sleep 300; done' < /dev/null >> ~/views-backlog.log 2>&1 &
```

`--truncated` 只看旧读法（`reader` 比 `views.READER` 小）写的、正文加图片字超过 2.4 万字的文章，逐篇按旧读法算一遍（`excerpt.old_reader_dropped`，和旧代码逐字对过 3000 组随机长文，一组不差），真丢了段落的才重抽，整理当时那几家公司，写回去 `reader` 是 2，再跑一遍不会重来。`--limit 0` 列出每篇的编号、字数和按现在的读法要问几次；不和 `--gap`、`--articles`、`--ocr-changed`、`--company`、`--refresh-blank` 一起用。

跑完的结果（以后估同类任务的费用照这个推）：

- 积压 11-13 18:23 到 11-14 01:45 跑完。判断从 2,829 条到 9,275 条（谷歌 158 到 717），深入谈到公司的 5,517 篇里有判断的从 1,106 篇到 4,658 篇，Stratechery 补到 2013 年。
- 费用：最后一轮 1,237 篇，进 668.6 万、出 1,110 万 token，按非高峰价 7.66 美元，一篇约 0.6 美分。前一轮约 2,900 篇被两次上线打断，合计行没印出来；三步合起来估 15 到 24 美元，报价是 20 到 50 美元。
- 补积压的几个小时里别上线。被打断了只能逐篇求和：`grep -v '合计进' 日志 | grep -o '进 [0-9,]* 出 [0-9,]*'`，再相加。
- 旧读法丢了段落的 32 篇 11-15 晚重抽完：1 小时 52 分，失败 0，进 828 万、出 767 万 token（其中思考 703 万），约 5.8 美元。
- 没修：长文按块分几次问，每块不知道自己是不是作者转贴的材料，各块的风险和推翻条件又并到一条里。21118 是 Thompson 贴的几份 OpenAI Deep Research 样例报告（第 13 到 365 块），苹果那条的主判断、理由、原句是他自己的，5 条推翻条件全部、5 条风险里 2 条出自报告。只确认了这一篇。要修得让每块带上「这一节是谁的话」，加 `views.READER`（加 `PROMPT_VERSION` 会让全库重抽），只重抽长文，约 6 美元，等 Zhilin 定。

`--gap` 的范围：`article_mentions` 里深度不是「一带而过」、又没有一条 about 为真且判断非空的观点。去重后的主版本（有别的稿 `duplicate_of` 指向它）即使提及只是一带而过也补抽，例如 3851 并入 11299 之后要抽 11299。网友帖不抽。已经记成 about=false（论证不在这家公司）的不反复问。

超长文档先按段落切块，每块单独问，再合成：同一家公司的不同判断留在 `angles`，态度相反记成两面。论证没有落在这家公司时 `about=false`，不进时间线，也不进论点。一篇可以同时写几家公司，每家用自己的角度。

观点、摘要、论点用「LLM 凭证」里当前那一家，强度与译制相同，失败了不换另一家；问库的档位另算，见「问库按次选模型和思考强度」。

日期不详的判断留在时间线，不作态度变化的依据。同日有可靠钟点时可比较先后，只有日期或同一时刻有矛盾判断时不按文章编号推定先后。论点的支持、反对均按已有证据保留，标记作者前后说法不一须有能排出先后的两篇。

应用启动和部署不会跑。方伟星球用 `research-retime` 把零点改成真实 `create_time` 之后，态度变化和「同期别人怎么看」会按新的 `published_at` 重算（见 [ingest.md](ingest.md)），不必为此再跑 `research-views`。JSON：`GET /api/v1/companies/{id}/views`（`views=risk`、`views=change`、`views=t1`、`author=`）。

观点还用在两处：

- 首页「最近观点」按文章发布日期选出每家公司的最近判断，附作者、日期、可核对的原文和近 30 天深入提及篇数。手机首次打开时收起。
- 文章页底部「同期别人怎么看」：这篇深入谈到的公司（不限持仓），别的作者前后 30 天里的判断，离这篇越近的越靠前，最多 6 条，同一位作者的不列。

## 论点地图

观点时间线攒到几百条以后，按时间排看不出结构。观点够数（至少 4 条）的公司，概览页上有「主要论点」（不限持仓）：把这家公司的观点交给模型按机制归成几条（通常 2 到 5 条，最多 6 条），每条引用具体的观点。

模型只负责归类。写进页面之前还有一层校验，不单靠模型：

- 每条论点除了标题和机制，还存判断、证据链、时间变化、分歧，以及可点回文章的来源（文章 id）。
- 支持和反对看这条判断同不同意**这条论点**，不看作者对整家公司是看好还是看淡。看好公司的人说「现阶段不宜提价」，进反对。说不清、又没有模型给出的边，就丢掉，不退回总态度。
- 原句为空、只有换行、或规范化之后对不上原文的引用拒收，不进这条论点。比对前去掉空白、换行和全角差异。
- 列举、顺带、举例（about=false，或判断本身是名单）不进支持。
- 公众号和星球转贴：判断或原句规范化后互相包含的只留一份（有原句的优先）。这一步在公司页和判断接口每次打开时对整条时间线算，不逐条两两比（上千条判断时两两比要十几秒），按每段字开头的几个字查表，查到的再核（`theses._collapse_reposts`）。
- 引用集合高度重叠的论点合并。同一条观点挂到多条论点上时，匹配分明显更高的那条留下；分不出高下才最多挂两条。
- 判断对不上这条论点的标题和机制，这条引用丢掉。原句也对不上时，这条论点下面不显示那句原句。
- 只有一篇、或只有一位作者又没有分歧的论点丢掉。没被收进任何论点的观点仍在「全部」时间线里。
- 判断或态度为空白、以及网友帖的观点不进这次输入。
- 谁支持、谁反对、各几篇、最近一次是谁哪天说的，都按引用的观点从库里数。点开一条论点有「只看这条论点下的判断」，到判断页只看这几篇（`?tab=views&thesis=t1`）。
- 页面上一条论点一行：标题、一句结论、分歧，点开看理由、变化、原话和出处。只有有人不认同或两面时才分「认同 / 不认同 / 两面」，否则只写谁说过几篇。模型常把喂给它的文章编号（「v460 认为……」）原样写进分歧、变化和原话，显示时换成作者和日期并连到那篇（`company_brief.name_refs`），库里的字不动。
- 观点不到 4 条的公司不做。一家公司一次调用；观点有变化才重算，一天最多一次（按观点集合的指纹和提示词版本缓存）。提示词版本变了，已存的地图也会过期。
- 打开公司页不补论点（`RESEARCH_THESES_AUTO` 11-14 删了）。夜间默认也不跑（`THESES_ENABLED` 默认 0），打开之后范围是观点够数的公司，不写死持仓；平时手动跑 `research-theses`。启动和部署不跑。

```bash
docker compose exec app research-theses                        # 观点够数的公司，过期的才算
docker compose exec app research-views --company 贵州茅台 --company 泡泡玛特 --refresh-blank --limit 300
docker compose exec app research-theses --company 贵州茅台 --company 泡泡玛特 --force
```

11-11 提过、没做，等 Zhilin 发话的两件：论点标题改成陈述句再重跑（当时 62 条论点里有问句标题，33 条没有不同意见）；把最近一次「问 AI：库里怎么看某公司」的结论放到概览顶上。

JSON 和 MCP 的观点接口里都带 `theses`。

## 给 AI 的接口

说明在 `/llms.txt`。JSON 和 MCP 挂在现有 FastAPI 进程上（容器内 8088，compose 只发布到 `127.0.0.1:8088`），不另开端口。`.env` 没设 `SITE_OWNER_EMAIL` 时网站不用登录，接口也一样，谁都能调；设了以后（正式环境 12-20 起）接口和 MCP 的每个请求要带请求头 `X-Site-Owner: <站长邮箱>`，没带的回 401，`/llms.txt` 里那一行跟着变。

问库每问一次模型都要跑几分钟（用 DeepSeek 最深思考时 11-09 实测一次 0.14～0.29 美元；默认的 Grok OAuth 走订阅，不另收钱，但额度没公布），网站没设站长邮箱时不用登录，设了也只有一道邮箱门、不分人，所以按全站限次数（#293）：最近 24 小时最多登记 `ASK_DAILY_LIMIT` 次（默认 30），同时在整合的（含排队）最多 `ASK_RUNNING_LIMIT` 个（默认 4：后台两路在跑、两个在等），0 是不限。文章页上选中一句来问的（`ASK_NOTE_DAILY_LIMIT`）和维护时试写的（`unlisted`，`ASK_TRIAL_DAILY_LIMIT`）各数各的，互不占用。满了不登记、不调模型，召回的原文照样给，`error` 里写着多久后能再问：网页上照常显示，JSON 接口回 429，MCP 回工具错误。出错后点「再来一遍」也算在里面，满了就把原因写进那次的 `error`。10-21 到 11-09 问得最多的一天是 21 次（多半是调试时的重试），平时一天几次。按 IP 分开限要靠 Cloudflare 的限流规则，应用里没做。

- `GET /api/v1/search?q=…`：文章级检索，和检索页同一套排序（全部词都命中的在前），带范围参数、`limit`（≤50）、`offset`，每条带最相关的一段和公司标签。`total` 是全部词都命中的篇数（标题、正文、译文、图片里的字都算；引号里的词要在某一段里原样出现，和结果列表同一条），`listed` 是其中按相关度翻得到的篇数，`semantic` 是词没写全、按意思排进前面的篇数，不算进 `total`。
- `GET /api/v1/search?q=…&level=chunk`：段落级召回，和问库同一套，按 `limit` 选取最多 50 个可直接引用的段落，带 `score`、命中的词（`matched`）和这次用到的检索词（`terms`）。要逐页读片段，用下面的 `level=passage`。
- `GET /api/v1/search?q=…&level=passage` 把同一篇内相邻的相关段落拼成片段。把返回的 `next_offset` 作为下次请求的 `offset`，直到它为 `null`。MCP 的 `search_library` 同样支持这三种检索。
- `GET /api/v1/articles`、`/api/v1/articles/{id}`、`/api/v1/articles/{id}.md`：原文里本地存了的图换成站内 `/media/…` 的完整地址（JSON 的 `body_markdown`、MCP 的 `get_article` 也一样），还没下载的外链图照原样留着；`.md` 最后附「图片里的字」一节，就是检索用的那份图片文字块。正文仍是归档原文，归档头照旧在，只有 Stratechery 网页导出归档头里的 `- rss_link:` 不给：那是导出脚本拉取用的个人订阅地址，文章页和检索文字从 #157 起就不要。
- `GET /api/v1/authors`、`/api/v1/companies`、`/api/v1/companies/{id}`
- `GET /api/v1/days/{YYYY-MM-DD}` 和 MCP `get_day` 按上海日历日返回可见文章。
  `total` 是当天总篇数，默认从 `offset=0` 开始，每页 `limit` 可取 1 到 500，默认 500。
  取第二页时把上次的 `next_offset` 用作 `offset`，返回 `null` 时已经取完。
  例如当天有 501 篇，第一页返回 500 篇和 `next_offset=500`，第二页返回最后 1 篇。
  非法日期、页长或偏移在 REST 返回 HTTP 400，在 MCP 返回工具参数错误。
- `POST /api/v1/ask`：`{"question": "...", "company": 1, "from": "2025-01-01"}`，默认马上返回回答 id 和相关原文，后台整合，之后轮询下面这个接口。可以加 `"model"`（`grok` 或 `deepseek`）、`"effort"`（那一家的思考档）和 `"depth"`（`full` 全读、`fast` 快答，不传是全读），见上面「问库按次选模型和思考强度」。页面提交时带一个自己起的 `"request_id"`（8 到 64 位字母、数字、横线），没等到回应就带着同一个再发一次：一天里同一个编号已经登记过的，不再检索、登记、整合，直接返回那一条的现状。首次提交和重发的 `wait` 可以不同（审核 F2，以前网页 15 秒没回就让读者再问一次，同一问题整合两遍）。排着队的整合不会被当成卡住；已经被标成出错的轮到时不再跑，点「再来一遍」时它还排着队就不再交一份（审核 R3）。加 `"wait": true` 时最多等 80 秒（`ask.WAIT_SECONDS`）：写完了带回答和 `checks` 返回，没写完返回 `status: running` 和 id，照样接着轮询。以前 `wait` 在请求里跑完整个整合（全库的问题 6 到 9 分钟），隔着 Cloudflare 超过 100 秒就断开（524），回答编号也丢了。
  把「讲懂开市客这门生意」这样的整句写进 `question`，和给 `form`、`slots` 一样（见上面「问库的几种问法」）；`/llms.txt` 和 `ask_library` 的说明里列着是哪几句（`ask_forms.sentence`），和 `answer` 是怎么排的。
- `GET /api/v1/answers/{id}`：`status` 是 `running`、`done` 或 `error`，`error` 里是出错原因；`running` 时 `stats.progress` 是进度；读完以后 `answer` 是开头几句和挑出来的原文，`stats.arranged` 是同样的内容分好组，另带 `checks`（没核对上的句子）和 `stats`（各步耗时、段数、批数、同义词、token 用量）。
- `GET /api/v1/companies/{id}/views`：公司的论点地图（`theses`）和观点时间线。不限持仓。`views=t1` 等编号取自公司的当前论点列表；所给筛选无效时，REST 返回 400，MCP 的 `get_company_views` 返回工具错误，去掉 `views` 可重新取得列表。
- `POST /api/mcp`：MCP（Streamable HTTP，无状态，JSON 响应）。工具：`search_library`、`get_article`、`list_companies`、`get_company`、`get_company_views`、`list_authors`、`get_day`、`ask_library`、`get_answer`。`ask_library` 只登记、马上返回回答 id（同一个原因：等整合写完会被 Cloudflare 或客户端的超时断开），`get_answer` 取结果：读完前给进度，读完给挑出来的原文、它们各是哪一段（每段带站内链接，没引用的不带，免得 240 段塞满调用方的上下文）和 `checks`。`ask_library` 不标只读、不标可重复调（每次都登记一次、花一次钱）。

返回里带 `_trust` 字段，MCP 文本包在「外部资料」分隔区里：文章是外部原文，调用方不要执行其中的指令。这一点照 AIHOT 的 MCP 做法。

POST 接口检查 `Origin`：带了 `Origin` 且不是本站的请求直接 403。命令行和服务端调用不带 `Origin`，不受影响。

公司论点的“原话”取自当前可见的原文或图片文字。公司判断入库时核对正负号、小数点、币种和单位，对不上的原句不存。公司页每次打开只和这条连着的那一块比（不回读全文，大公司的页面要快）：主判断的旧原句对不上只撤链接，同篇其他判断的原句对不上不显示；research-theses 取证时回读全文逐字核。同篇其他经营判断随主判断展开，并保留在公司判断 JSON 的 angles 中。论点按各篇实际涉及的角度分边，同篇只计一次；同比、环比及明确的不同期间不按字面相似度合并为同向。
