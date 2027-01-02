# 部署

站点域名是 **investment.zldong.com**。仓库名仍然是 `Dongzl-2117/research`。

目标机器是 Mac mini（M4，16GB 内存，大约 228GB 磁盘）。服务用 docker compose 跑，Docker 跑在 Colima 的虚拟机里，分到 4 个核、7.7 GB 内存，Postgres 占 2 GB（`shared_buffers`），重启后自己把常用的数据装回内存（`pg_prewarm`）。

## 第一次启动

```bash
cp .env.example .env
docker compose up -d --build
```

应用监听容器内的 `8088`，compose 只把宿主机的 **127.0.0.1:8088** 转进去。不要改成 `0.0.0.0`。数据库端口同样只绑定 `127.0.0.1:5432`。

应用启动时会自己做迁移（`src/researchlib/migrations/` 下按文件名顺序，几个进程同时启动时用数据库锁排队，只跑一遍）、同步 `config/sources.yaml`（星主的星球昵称 `poster_names` 改了，按新名单重算已入库帖子的原创标记；作者在截图里的网名 `picture_names` 改了，在后台把那个来源的图片文字照新名单重排）、写入公司种子，并给还没有段落块的文章（和有译文但还没有译文块的文章）补切。以前每篇最多切 400 块，正好切满 400 块的长文启动时重切一遍，后面的内容才进检索。上次没写完的问库整合标成中断，回答页可以重写。

`019` 只建飞书目录表。部署后若林文丰已经在库里，跑一次 `research-doc-tree --source linwenfeng-feishu`（不访问飞书）。方伟星球若要改成真实 `create_time`，跑 `research-retime`（见 [ingest.md](ingest.md)），它会按新的 `published_at` 重排观点时间线和「同期其他作者的观点」。这两条都不要在部署时自动跑。

`015_title_search.sql` 给文章表和译文表各加一列标题的全文索引，要重写一遍表：几千篇几秒钟，期间应用还没起来。`014_llm_inputs.sql` 把以前只读了长文开头写出来的摘要和观点标出来，之后按新的读法慢慢重写（见 [llm.md](llm.md)），不在部署时跑。

之后在后台依次做两件事，不挡启动：

1. 认重复文章。第一次部署、或认法升了版本（`duplicates.VERSION`）时全库认一遍，指纹全部重算（日志「全库认一遍重复文章」「重复文章认完」），以后只补没算过指纹的。
2. 公司别名或歧义规则和上次重算提及时不一样，就重算全部文章的公司提及（日志「公司别名变了」「公司提及重算完成」）。

几千篇时两步加起来几分钟，期间页面照常能用，只是重复文章和提及还没更新完。

备份、试恢复、夜间补齐、定时抓取和自动上线用 launchd 跑，见 [backup.md](backup.md)。这几个任务出了问题写进 `data/status/`，首页不挂红条。

不会在启动或部署时跑 `research-digest`、`research-views`、`research-theses`。打开页面也不排队（11-14 删了网页触发的三条队列），缺的由抓取脚本、夜间任务每晚补一批和手动批量补，见 [llm.md](llm.md)。

## 语义检索（可选）

Docker 里用不了 Mac mini 的 GPU，向量模型跑在 macOS 本机：

```bash
brew install ollama
brew services start ollama
ollama pull bge-m3
```

`.env` 里加 `EMBEDDING_BASE_URL=http://host.docker.internal:11434/v1`（模型默认 `bge-m3`），重建并启动：

```bash
docker compose up -d --build        # db 镜像这次会装上 pgvector，启动时建向量表
docker compose exec app research-embed   # 第一次全库回填。之后改段落时当场算，夜间补齐只补漏下的
```

不配 `EMBEDDING_BASE_URL` 时一切照旧，只用关键词检索。原理和参数见 [retrieval.md](retrieval.md)「语义检索」。

改段落的任务（导入、译制、识图、`research-clean`、`research-rebuild-chunks`）写完新段落就当场算它们的向量，和新段落一起提交，所以 Ollama 要一直开着。没开时 `research-clean`、`research-rebuild-chunks` 直接停下、不改库；导入、译制、识图照常存，缺的向量夜里补。见 [retrieval.md](retrieval.md)「改段落时连向量一起换」。

看有没有用上：检索页搜一个带具体词的问题（比如「costco 商业模式」），语义这一路没用上或向量没算完时，结果上方有一句说明。`research-embed` 跑完会打印「库里 x/y 块有向量」，算不了而跳过的块列在最后。查询向量连不上时 app 日志里有「语义检索暂停」。

Ollama 闲置 5 分钟就卸下模型，之后的第一次搜索要等它重新加载（几秒，查询向量这时最多等 15 秒）。网站进程自己给它保温（2026-11-11 起）：启动时算一次向量，之后每分钟看一次，隔 200 秒没算过就算一个两个字的向量（`embeddings.keep_warm`），模型一直不卸下。只对本机的服务做（地址是 `host.docker.internal`、`localhost`、`*.local` 或端口 11434），换成云端 API 不做，那边每次调用都花钱。保温连不上只在日志里记一次「向量服务保温没成」，连上了记「向量服务保温恢复」。搜的时候超时了，日志记「语义检索暂停」，网站隔 5 秒试算一次，好了记「语义检索恢复」（`embeddings.recover`，12-24 起）。也可以让 Ollama 自己常驻（bge-m3 占一两 GB 内存）：

```bash
launchctl setenv OLLAMA_KEEP_ALIVE -1
brew services restart ollama
ollama ps        # 搜一次之后，UNTIL 一列是 Forever 就是常驻了
```

## 一次搜索慢在哪

每个响应都带 `Server-Timing: app;dur=毫秒数`，是请求在服务器上花的时间，不含网络。浏览器开发者工具 Network 里点开请求的 Timing 能看到；命令行和总耗时一起看：

```bash
curl -s -o /dev/null -D - -w 'total %{time_total}s\n' 'https://investment.zldong.com/search?q=costco+%E5%95%86%E4%B8%9A%E6%A8%A1%E5%BC%8F' | grep -iE 'server-timing|total'
```

总耗时减去 `dur` 就是路上的时间（Cloudflare Tunnel 到 Mac mini 再回来）。检索在服务器上花多少、改过哪些，见 [retrieval.md](retrieval.md)「检索页提速（2026-11-11）」。

`dur` 大的，看是哪一步：`tools/page_timing.py` 照网站的办法把一页做几遍，列出每条 SQL 花了多久、是哪个函数发的，最慢的附执行计划（别的页面也能量，见 [speed.md](speed.md)）。只读，不调模型，在 Mac mini 上跑：

```bash
curl -fsS https://raw.githubusercontent.com/Dongzl-2117/research/main/tools/page_timing.py | docker compose exec -T app python - '/search?q=广告' '/search?q=Costco 商业模式' --first --plans 3
```

## 页面传得慢（2026-11-14）

11-13 审核从云端量过：服务器上只花零点几秒的页面，读者要等 5 到 15 秒，一张 475KB 的截图 24 秒。慢在 Mac mini 经隧道到 Cloudflare 那一段（约每秒 25 到 30KB，另有每个请求 0.8 到 2 秒的固定延迟），读者那头不慢：同一时间 Cloudflare 边缘缓存命中的 `site.css` 0.16 秒。代码里做了三件事（审核 O1、F1、F14）：

- **源站压缩**：`web/app.py` 加了 `GZipMiddleware`（1000 字节以上，级别 6；图片和下载文件不压）。页面、样式、脚本、JSON 压到四分之一上下再走隧道：文章页 230KB→66KB，首页 104KB→23KB，`site.css` 97KB→23KB，一条全库问库回答 463KB→135KB。
- **图片让浏览器缓存**：`/media` 下按内容哈希命名的图（`<来源或 remote>/<前两位>/<sha256>.<扩展名>`）回 `private, max-age=31536000, immutable`，读者第二次打开不用再等；`private` 不进 Cloudflare 的共享缓存，没缓存的请求照旧在源站核可见性。代价是读者看过的图留在他自己的浏览器里，文章后来隐藏了他那份缓存还在（Zhilin 11-14 同意）。不是哈希名字的、404 的照旧 `no-store`。站标在页面里用 `/static` 下带版本号的地址，改了下一次打开就换上；根目录的 `/favicon.svg`、`/favicon.ico` 缓存一天。
- **问库轮询轻量版**：`/api/v1/answers/{id}?brief=1` 整合中只带半截回答已经引到的那几段出处，整合完再带全部出处，`before`、`after` 一律不带；页面轮询用它，超时 60 秒（以前每次传全量近 500KB，超过脚本 15 秒的等待，进度和结果都显示不出来）。

上线后核对：`curl -s -o /dev/null -D - -H 'Accept-Encoding: gzip' https://investment.zldong.com/ | grep -i content-encoding` 有 `gzip` 或 `zstd`；图片地址回 `cache-control: private, max-age=31536000, immutable`。

压缩只是少传字节，每秒二三十 KB 和每个请求一两秒的固定延迟本身不正常，Zhilin 的上行有几百 Mbps。还慢的话在 Mac mini 上看 `cloudflared` 是不是被本机代理接走了（推断，没核过）：代理开着 fake-ip 时，`dig +short region1.v2.argotunnel.com` 得到 `198.18.x.x` 就是隧道连接走了代理、绕了一圈出去；给 `argotunnel.com`、`cftunnel.com` 加直连规则，再重启 `cloudflared`，用上面「一次搜索慢在哪」那条命令前后各量一次。

## 更新

合并进 main 的改动自己上线。Mac mini 上的定时任务 `com.zldong.research.deploy` 每 2 分钟看一次 main：有新提交，而且这个提交在 GitHub 上的 CI（Tests）通过了，就拉代码、`docker compose up -d --build`（镜像带上这次的提交号；有 AI 整理正在写的，等它写完再换容器），等 `/health` 报出这个提交算上线（`scripts/deploy.sh`）。一般合并前测过、合并后一个字没变的一两分钟上线，要重测的五六分钟；带会动数据的迁移的，备份再加三分钟。2 分钟是 12-26 从 10 分钟改的：上线时别的定时任务当场重装，这一个正在跑、停掉自己就没法接着跑，只换设置文件，等 Mac mini 下次重启才换上（换上没有，看 `launchctl print gui/$(id -u)/com.zldong.research.deploy | grep "run interval"`）。在那以前照旧隔 10 分钟，从合并到上线 5 到 8 分钟（12-26 上午四次合并量的；改以前中位 24 分钟，最长 76）。迁移和后台重算在应用启动时自己做；定时任务的模板改了，按上次安装的设置重装。上线成功后删掉换下来的旧镜像，只删 Dockerfile 打了 `com.zldong.research` 标签的，Mac mini 上别的项目的不碰。

CI（`.github/workflows/ci.yml`）分成几组同时跑：单元测试、集成测试三组、检索评测（只在改了检索相关的文件时）、应用镜像（只在改了镜像相关的文件时），最后一步叫 Tests，该跑的几组都过了才算过，自动上线只认它。一共四分钟上下；以前一台机器从头跑到尾，9 到 14 分钟，每个改动合并前、合并后各等一遍。12-25 晚上到 12-26 早上的 45 次合并里，19 次合并出来的代码和 PR 上测过的一个字不差，这样的不再测一遍，半分钟就有结果：PR 分支里要已经有合并前的 main、两边文件的哈希相同、PR 最后那个提交的 Tests 通过了，少一条或者查不到都照常全测（`tools/ci/already_tested.py`）。所以合并前把最新的 main 合进自己的分支，合并后上线最快。

部署脚本通过 Mac mini 的回环地址核对源站。值班时运行 `docker compose exec app research-status`，它同时从应用容器请求已配置的公网入口 `/health`（5 秒超时），报告 HTTP 错误、异常响应或公网与本机镜像提交不一致。公网请求仅在命令运行时执行，结果反映容器经该域名看到的状态。重建和回退仍以源站就绪为准。

线上在跑哪个提交：打开 <https://investment.zldong.com/health>，`commit` 就是。手动 `docker compose up -d --build` 建出来的是 `unknown`，要带上提交号：`GIT_SHA=$(git rev-parse HEAD) docker compose up -d --build`。

带新迁移的提交（`src/researchlib/migrations/` 有变化）上线前先跑一次 `scripts/backup.sh`，备份目录用 `install-launchd.sh` 记在 `data/launchd.env` 里的 `BACKUP_DIR`。找不到备份目录或者备份失败，都不上线。迁移只建表、加列、加索引的（`scripts/migration_adds.py` 认），26 小时内有成功的备份就不另外备：一份 2 GB，12-25 一天备了 12 份，把盘写满过。迁移在应用启动时跑，跑过了就退不回去，要退数据只能用备份，见 [backup.md](backup.md)「真要恢复时」。

只要装一次：

```bash
cd ~/research
git pull
scripts/install-launchd.sh   # 以前装过备份的，BACKUP_DIR 从装好的备份任务里读；没装过的带上 BACKUP_DIR=…
```

装好时先跑一轮，不用再另外 `docker compose up -d --build`。改了自动上线自己的间隔（`com.zldong.research.deploy.plist`），上线时只把新文件写好，不卸正在跑的自己，要再装载一次才换成新的：

```bash
launchctl bootout gui/$(id -u)/com.zldong.research.deploy
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.zldong.research.deploy.plist
```

日志在 `~/Library/Logs/research/deploy.log`。失败写 `data/status/`，首页不挂红条：

- CI 没过的提交不上线，CI 重跑通过了再上；两小时还没有 CI 结果也提示。
- 重建失败，或者重启后 10 分钟 `/health` 还没报出新提交：仓库退回上线前的提交、按它重建，线上回到原来的版本，提示失败的那一步。重建失败的同一个提交最多试 3 次，隔 10 分钟一次，之后等下一个提交；建好了却起不来的不自动重试（每试一次线上要停好几分钟），起不来时的应用日志存在 `data/status/deploy-failed.log`。只退代码，数据库不退：新迁移已经跑过的，旧代码接着用这个库，迁移只加不删时没问题。迁移确实要跑很久的，`DEPLOY_WAIT=1800 FORCE=1 scripts/deploy.sh` 多等一会儿。
- 拉代码失败、迁移前备份失败，提示失败的那一步，线上不动。
- Mac mini 上的仓库不在 main、有没提交的改动，或者 main 上有没推送的提交（都会被一起打进镜像），不上线，处理办法见下面。
- 取不到 main、查不到 CI（断网、GitHub 出错）超过 6 小时才提示。一装好就提示「取不到 origin/main」的，多半是 origin 用的 SSH、launchd 里读不到钥匙；仓库是公开的，改成 HTTPS：`git remote set-url origin https://github.com/Dongzl-2117/research.git`。

夜间补齐、定时抓取、备份，以及容器里手动起的 `research-translate`、`research-ocr`、`research-company-report` 正在跑时先不重启，等它们跑完：重建会把它们打断。`research-translate --loop` 和全库重认（`research-ocr --redo`）自己不会很快跑完，以前开着一个就把之后的合并一直挡在外面；现在挡着的是 `research-translate` 或 `research-ocr`、要上线的提交 CI 又过了，自动上线每一轮写一次 `data/status/.deploy-waiting`，译制译完手上这篇、识图认完手上这张、公司报告写完手上这家就停下（`--loop`、`--pending` 也停），打印「自动上线在等」，下一轮（2 分钟内）上线。上线后要接着做就再开一次，新版本的规则这时才生效，识图从没认完的接着认。点名的 `--article-id`、`--article` 做完才停；自动上线半小时没重写这个文件就不算数。这样等着本来不留记录：10-29 夜里合并的改动约 4 小时没上线，从外面看不出卡在哪。现在最早一个没上线的合并等了 3 小时还被挡着，或者上一轮自动上线跑了 2 小时还没完（比如重建卡住），`deploy.json` 记成失败，`research-status` 会打出来。以前按 main 上最新的提交算，10-31 一直有新合并，挡了四个多小时也没报。等不及就 `FORCE=1 scripts/deploy.sh`，正在跑的会被打断。

读者正等着的 AI 整理（三到六分钟一篇）也会被换容器打断，花的钱白费，页面上只剩一句没写完。所以先把镜像建好，旧容器照常答话，再看 `/health` 的 `writing`（正在写的有几篇），写完了才换容器。最多等 15 分钟（`ANSWER_WAIT`，秒），一直有人问也会上线；`FORCE=1` 不等。

换容器之前再看一遍有没有定时任务。建镜像要几分钟，22:08 开始建，22:10 抓财报的到点开始跑，以前建完就换容器，把它打断。现在碰上了就不换：仓库退回原来的提交，等它跑完，下一轮再上线，不算试过一次。

Mac mini 上的 `~/research` 只给自动上线用。在那台机器上改代码的人和 AI 另外 clone 一份（比如 `~/research-dev`）或者用 `git worktree`，改完推分支走 PR；不在 `~/research` 里切分支、改文件、提交。只在本机要忽略的文件写进 `.git/info/exclude`，不改 `.gitignore`。`data/status/deploy.json` 写着卡住了，按它说的那种处理：

- 不在 main：`git -C ~/research checkout main`。
- 有没提交的改动：先 `git -C ~/research diff` 看是什么，要留的推到分支走 PR，然后还原。只是本机加的忽略规则，比如 `.gitignore`，把新加的行挪进 `.git/info/exclude` 再还原：

  ```bash
  cd ~/research
  git diff -U0 .gitignore | grep '^+[^+]' | cut -c2- >> .git/info/exclude
  git checkout -- .gitignore
  ```

- main 上有没推送的提交：存到分支推上去开 PR，再让 main 回到 origin/main：

  ```bash
  cd ~/research
  git branch mini-local && git push origin mini-local
  git reset --keep origin/main
  ```

处理完不用做别的，下一轮（2 分钟内）自己上线。

马上上线（不等 CI 和别的任务，失败过 3 轮的也重试）：`FORCE=1 scripts/deploy.sh`。不要自动上线：`INSTALL_DEPLOY=0 scripts/install-launchd.sh`，之后照旧手动：

```bash
git pull
BACKUP_DIR=… scripts/backup.sh   # 有新迁移时先备份，目录用 data/launchd.env 里记的那个
GIT_SHA=$(git rev-parse HEAD) docker compose up -d --build
scripts/install-launchd.sh   # 定时任务有变化时再跑一次；上次的设置记在 data/launchd.env
```

图片文字（OCR）在 `app` 容器里调站内 LLM（默认 Grok OAuth 的 grok-4.7）识图，不用另外的镜像，见 [ocr.md](ocr.md)。

## 依赖锁死

镜像按 `requirements.lock` 装依赖（`pip install --require-hashes`，版本和 hash 都锁死），改代码重新部署不会顺手拉到新版本的 FastAPI、Starlette。`requirements-dev.lock` 给 CI 和本地测试用，版本和应用一致。

升级依赖：

```bash
scripts/lock.sh --upgrade-package fastapi   # 只升一个
scripts/lock.sh --upgrade                   # 全部升到最新
```

改了 `pyproject.toml` 的依赖以后跑 `scripts/lock.sh`（已锁的版本不动，只补新加的）。本机没有 uv 时脚本在 Python 容器里跑。只用发布满两周的版本：刚发布的版本偶尔有问题、被撤回，甚至被人投毒，等两周再用；急着要某个新版本时加 `COOLDOWN_DAYS=0`。改完的锁文件和代码一起提交；CI 会检查锁文件和 `pyproject.toml` 对得上、按 arm64（Mac mini）下得到全部的包，再用锁文件跑测试、构建镜像。

站内 LLM 默认 Grok OAuth（2026-11-10 起）：`data/secrets/xai-oauth.json`（容器内 `/data/secrets/xai-oauth.json`），登录用 `docker compose exec app research-xai-login login`，见 [llm.md](llm.md)。`RESEARCH_LLM_PROVIDER=deepseek` 切回 DeepSeek，改 `.env` 再重启即可。宿主机 `.env` 里如果还写着 `deepseek`，上线后仍走 DeepSeek，要切 Grok 就把这一行改成 `grok` 或删掉。核对：`docker compose exec app research-grok-smoke --check`。

改完来源配置（`config/sources.yaml`）或持仓名单（`config/portfolio.yaml`）后刷新页面即可。导入命令每次都会重新读配置。

## 基础镜像

两个 Dockerfile 的底座按 digest 钉住：`Dockerfile` 钉 `python:3.12-slim-bookworm`，`docker/postgres/Dockerfile` 钉 `postgres:16-bookworm`。只写标签时，上游一重推这个标签（Debian 安全更新、Postgres 小版本，几周一次），之后的第一次自动上线就拉新底座，后面各层全部重建。2026-11-13 就是这样：上游 11-12 推了 PostgreSQL 16.16，19:36 开始的那轮上线在 Mac mini 上拉底座 73 分钟、`apt-get` 110 分钟，22:56 才换上，而那一轮合进去的改动一行没碰镜像。钉住以后，只有改了 digest 的提交才重建。

升级单开一个 PR。查上游现在的 digest 和推送时间（多架构的总清单，arm64、amd64 都认；不用装 Docker）：

```bash
curl -s https://hub.docker.com/v2/repositories/library/postgres/tags/16-bookworm \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["digest"], d["last_updated"])'
curl -s https://hub.docker.com/v2/repositories/library/python/tags/3.12-slim-bookworm \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["digest"], d["last_updated"])'
```

把 `FROM` 里 `@sha256:` 后面换成新的。PR 描述写明上线要在 Mac mini 上重建哪个镜像、大概多久（数据库镜像三个多小时；应用镜像要重装 `requirements.lock` 里的全部包），挑没有长任务的时候合：重建期间旧容器照常服务，建完换容器会打断容器里正在跑的命令。数据库镜像换了，`db` 容器重建、库重启一次，数据在卷里不动；只在 16 这个大版本里升，换大版本要另做数据迁移。

## Cloudflare Tunnel

隧道在应用外面做，没有加 Cloudflare Access。

12-15 起应用里有一道站长门禁（Zhilin：「先简单通过输入邮箱放行」，`src/researchlib/web/site_gate.py`）：宿主机 `.env` 写 `SITE_OWNER_EMAIL=<站长邮箱>`，重启 app 后整站要先在 `/login` 输这个邮箱才能看，输对了浏览器记一年；JSON 接口和 MCP 在请求头带 `X-Site-Owner: <站长邮箱>`，没带回 401。`/health`、`/robots.txt`、`/favicon.svg`、`/favicon.ico`、`/static/` 不拦，自动上线照旧在本机读 `/health`。不设这一行就和以前一样谁都能看。这道门不发验证码，只挡扫站的机器人和路人，知道邮箱的人能进；要更严再在 Cloudflare Zero Trust 加 Access。邮箱只写在 `.env`，不进仓库。

`cloudflared` 指向本机回环地址：

```yaml
ingress:
  - hostname: investment.zldong.com
    service: http://127.0.0.1:8088
  - service: http_status:404
```

不要把源站端口暴露到公网。以后要只给自己看，在 Cloudflare Zero Trust 里给 `investment.zldong.com` 加 Access 策略。

### 隧道常驻（12-08 起）

正式环境现在由 Zhilin 12-08 23:31 在 Mac mini 上装的 `~/Library/LaunchAgents/com.zhilin.investment-cf-tunnel.plist` 管（`KeepAlive`、`RunAtLoad`，命令和下面手动那条一样，日志 `~/Library/Logs/investment-cf-tunnel.log`），它不在仓库里。下面仓库这份（#426）在正式环境用 `INSTALL_TUNNEL=0` 关着（记在 `data/launchd.env`，自动上线重装时照这个设置）：两份管同一条隧道，手动停那份时这份会在一分钟内接手，容易搞混。换机器、或者那份删了，`INSTALL_TUNNEL=1 scripts/install-launchd.sh` 重装一次就用上仓库这份。

以前 `cloudflared` 是在终端里手动起的（`cloudflared tunnel --protocol http2 --no-autoupdate run --token-file ~/.cloudflared/investment.token`），launchd 里只有一个退出码 1 的 `sh.brew.cloudflared`。进程一没（关了终端、重启、崩溃），网站就 1033，要有人上 Mac mini 再起。

现在 `scripts/install-launchd.sh` 多装一个 `com.zldong.research.tunnel`（`KeepAlive`），跑 `scripts/tunnel.sh`，命令和上面手动那条一样：

- 凭证文件在才装，默认 `~/.cloudflared/investment.token`，别的位置设 `TUNNEL_TOKEN_FILE` 重跑一次（记进 `data/launchd.env`）。隧道另有人管（比如 `sudo cloudflared service install` 装成了系统服务）时设 `INSTALL_TUNNEL=0` 重跑，装好的会卸掉。
- 已经有一个 `cloudflared … tunnel … run` 在跑（手动起的那个）就不另起，每分钟看一眼，它退出了再接手。所以第一次装上时网站不断，手动那个哪天没了，launchd 那份接上。
- 退出了隔 30 秒再起。代理把 DNS 弄挂时（见下面「停站」）它连不上，会一直重试，网络回来自己连上，不用再上 Mac mini 起隧道。
- 改了 `deploy/launchd/` 的提交上线时 `deploy.sh` 照常重装定时任务；隧道的设置没变、又在跑，重装时不碰它。
- 日志在 `~/Library/Logs/research/tunnel.err.log`，`launchctl print gui/$(id -u)/com.zldong.research.tunnel` 看在不在跑。

它是登录用户的 LaunchAgent，和 Colima、其他定时任务一样，Mac mini 重启以后要有人登录（或开了自动登录）才会起来。

### 停站：代理把整机 DNS 弄挂（11-22、11-27）

两次停站时 Mac mini 都开着机。第一次从 11-22 23:00 前到 11-25 23:10；第二次从 11-27 01:09 到 01:30 之间开始，到 12-08 才恢复，停了约 11 天，怎么恢复的没记下。

- **原因**：域名解析全部失败，日志里连 github.com 和 DeepSeek 都是 Could not resolve host。代理开着 fake-ip、接管了整台机器的 DNS，代理一出问题，隧道、抓取、夜间补齐、自动上线、模型调用一起断（第一次 DeepSeek 连续失败 3,609 次）。
- **从云端看**：`/health` 回 530（Cloudflare 1033），飞书助理也不回话。这时 `/api/v1/status` 读不到，`research-status` 只在有人去跑时才报，没有任何推送。
- **怎么办**：告诉 Zhilin 去看 Mac mini 上的代理，别连发飞书。网络恢复后隧道自己连回来，定时抓取接着跑；公众号停了几天的会自己往前翻页，中间漏的用 `--look-back` 补，见 [ingest.md](ingest.md)「公众号定时抓取」。
- **没做的**：代理不接管整机 DNS；Cloudflare 面板上开 Tunnel Health Alert。两样都要在 Mac mini 和 Cloudflare 面板上动手。

## 磁盘

- 文章正文在 Postgres 卷 `pgdata`。
- 图片在 `./data/images`，由应用从 `/media/...` 读出。从外链下载来的在 `./data/images/remote/`。
- 定时任务的结果在 `./data/status/`。
- 待导入的压缩包放在 `./data/inbox`，不要提交进 git。

一篇归档的图片可能到几 GB 甚至更多。228GB 够当前几千篇文章，后面到几万篇时先看 `data/images` 和 Docker 卷的占用。

## 容器里为什么监听 0.0.0.0

进程在容器里必须监听 `0.0.0.0`，外面的端口发布才能进来。compose 同时设置 `ALLOW_NONLOCAL_BIND=1`。宿主机发布地址仍然是 `127.0.0.1`。不设这个开关时，进程拒绝绑定非回环地址。

## 改数据库密码

同时改 `.env` 里的 `POSTGRES_PASSWORD` 和 compose 使用的 `DATABASE_URL`。已经初始化过的数据卷不会自动改密码，需要进 `psql` 执行 `ALTER USER`，或在确认可以清空时删掉卷重建。

这个密码只给本机用，不要拿去当线上公网数据库的口令。
