// 搜索页、AI 整理的几页和文章页提问的浏览器验收：页面由 tools/ask_pages_fixture.py 生成，只连本机，外网全部拦截，不调模型。
//   ASK_PYTHON=python node tools/ask_pages_smoke.cjs            （要能 require playwright 或 playwright-core）
//   ASK_EVIDENCE_DIR=/tmp/ask 留下页面和截图；ASK_CHROMIUM 指定浏览器；ASK_ONLY=文章页 只跑名字里有这几个字的
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const { chromium } = (() => { try { return require('playwright'); } catch { return require('playwright-core'); } })();

const root = path.resolve(__dirname, '..');
const KINDS = ['explain', 'compare', 'change', 'debate', 'critique'];
const TYPES = { '.html': 'text/html', '.css': 'text/css', '.js': 'text/javascript', '.svg': 'image/svg+xml' };
const DESKTOP = { viewport: { width: 1440, height: 900 } };
const PHONE = { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true };
// iPhone Duo 展开横放，工具栏露着的时候。
const DUO = { viewport: { width: 951, height: 585 }, hasTouch: true, isMobile: true };
const FOLDED = { viewport: { width: 382, height: 580 }, hasTouch: true, isMobile: true };

(async () => {
  const directory = process.env.ASK_EVIDENCE_DIR || await fs.mkdtemp(path.join(os.tmpdir(), 'ask-pages-'));
  await fs.mkdir(directory, { recursive: true });
  const made = spawnSync(process.env.ASK_PYTHON || 'python', ['tools/ask_pages_fixture.py', directory], { cwd: root, encoding: 'utf8' });
  assert.equal(made.status, 0, made.stderr);

  // /ask/7 读到第几步（0 分批读，1 从头再看，2 好了）、文章页那一条回答写到哪里（note），由各项检查自己拨。
  const state = { step: 0, down: false, parts: 0, posts: [], note: 'done', limited: false, fetched: [], searched: [], moved: false };
  const server = http.createServer(async (req, res) => {
    const { pathname, searchParams } = new URL(req.url, 'http://localhost');
    if (req.method === 'POST') {
      let body = '';
      for await (const chunk of req) body += chunk;
      if (pathname === '/api/v1/ask') {
        state.posts.push({ pathname, ...JSON.parse(body) });
        res.writeHead(state.limited ? 429 : 200, { 'content-type': 'application/json; charset=utf-8' });
        res.end(JSON.stringify(state.limited ? { id: null, error: '今天问满了，3 小时后能再问。先看找到的原文。' } : { id: 30 + state.posts.length, status: 'running' }));
        return;
      }
      const part = Boolean(req.headers['x-part']);
      state.posts.push({ pathname, part, ...Object.fromEntries(new URLSearchParams(body)) });
      if (part) {
        // 搜索页的脚本交的，只要最上面那一块。
        if (state.down) { res.writeHead(503).end(); return; }
        const block = await fs.readFile(path.join(directory, state.limited ? 'made-none.html' : 'made-0.html'));
        res.writeHead(200, { 'content-type': 'text/html; charset=utf-8', 'X-Answer-Status': state.limited ? 'none' : 'running' });
        setTimeout(() => res.end(block), 300);
        return;
      }
      setTimeout(() => res.writeHead(204).end(), 300);
      return;
    }
    let name = {
      '/ask/7': state.step === 2 ? 'made.html' : 'made-running.html', '/ask/7/passages': 'passages.html', '/articles/1': 'article.html',
    }[pathname] || pathname.slice(1);
    // 搜索页：没有要找的词是首页，有就是结果；state.moved 以后次序换过。
    if (pathname === '/search') {
      state.searched.push(Object.fromEntries(searchParams));
      name = !searchParams.get('q') ? 'home.html' : state.moved ? 'found-moved.html' : 'found.html';
    }
    if (/^\/articles\/[2-9]$/.test(pathname)) name = 'article.html';
    if (/^\/ask\/\d+\/note$/.test(pathname)) {
      state.fetched.push(Number(pathname.split('/')[2]));
      if (state.down) { res.writeHead(503).end(); return; }
      name = `note-${state.note}.html`;
      res.setHeader('X-Answer-Status', state.note);
    }
    if (pathname === '/ask/7/part') {
      state.parts += 1;
      if (state.down) { res.writeHead(503).end(); return; }
      name = `made-${state.step}.html`;
      res.setHeader('X-Answer-Status', state.step === 2 ? 'done' : 'running');
    }
    const target = path.resolve(directory, decodeURIComponent(name));
    if (!target.startsWith(directory + path.sep)) { res.writeHead(403).end(); return; }
    try {
      const data = await fs.readFile(target);
      res.setHeader('content-type', `${TYPES[path.extname(target)] || 'application/octet-stream'}; charset=utf-8`);
      res.end(data);
    } catch { res.writeHead(404).end(); }
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const origin = `http://127.0.0.1:${server.address().port}`;
  const browser = await chromium.launch({ executablePath: process.env.ASK_CHROMIUM || undefined });
  const results = [];

  async function check(name, options, file, run) {
    if (!name.includes(process.env.ASK_ONLY || '')) return;
    const context = await browser.newContext(options);
    const page = await context.newPage();
    const errors = [];
    page.setDefaultTimeout(5000);
    page.on('pageerror', (error) => errors.push(error.message));
    await page.route('**/*', (route) => (route.request().url().startsWith(origin + '/') ? route.continue() : route.abort()));
    // 隔几秒取一次，验收时等不了那么久。
    await page.addInitScript(() => {
      const native = window.setTimeout.bind(window);
      window.setTimeout = (run, delay, ...rest) => native(run, delay >= 2000 ? 150 : delay, ...rest);
    });
    Object.assign(state, { step: 0, down: false, parts: 0, posts: [], note: 'done', limited: false, fetched: [], searched: [], moved: false });
    try {
      await page.goto(origin + file);
      await run(page);
      assert.deepEqual(errors, []);
      results.push({ name, passed: true });
    } catch (error) {
      results.push({ name, passed: false, error: error.message });
      await page.screenshot({ path: path.join(directory, `failed-${results.length}.png`) }).catch(() => {});
    } finally { await context.close(); }
  }
  const opened = (page) => page.locator('.note:visible').count();
  const settle = (page) => page.waitForTimeout(200);

  try {
    const pages = ['/search', '/search?q=1', '/ask/7', '/made.html', '/made-error.html', '/past.html', '/ask/7/passages', '/error.html',
      '/articles/1', '/article-pairs.html',
      ...KINDS.map((kind) => `/${kind}.html`)];
    for (const file of pages) {
      await check(`各种宽度、深色都不横向溢出：${file}`, DESKTOP, file, async (page) => {
        for (const colorScheme of ['light', 'dark']) {
          await page.emulateMedia({ colorScheme });
          for (const width of [320, 390, 669, 768, 860, 951, 1024, 1159, 1180, 1440, 1920]) {
            await page.setViewportSize({ width, height: 900 });
            const wide = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
            assert(wide <= 1, `${colorScheme} ${width} 宽时多出 ${wide}px`);
          }
        }
        await page.setViewportSize(DESKTOP.viewport);
        await page.screenshot({ path: path.join(directory, `${file.replace(/\W+/g, '-').slice(1)}.png`), fullPage: true });
      });
    }

    await check('时期图：几段左右排开，每一段里的字从上往下排，柱子都立在同一条线上', DESKTOP, '/change.html', async (page) => {
      const turns = await page.locator('.turns li').evaluateAll((items) => items.map((item) => {
        const box = (node) => node.getBoundingClientRect();
        const lines = [item.querySelector(':scope > b'), ...item.querySelectorAll(':scope > span:not(.pe)')].map(box);
        return {
          left: box(item).left, base: box(item.querySelector(':scope > b')).top,
          stacked: lines.every((line, k) => !k || (line.top >= lines[k - 1].bottom - 1 && Math.abs(line.left - lines[0].left) < 1)),
          bars: [...item.querySelectorAll('.pe')].map((bar) => box(bar).bottom),
        };
      }));
      assert.equal(turns.length, 2);
      assert(turns[1].left > turns[0].left + 100);
      for (const turn of turns) {
        assert(turn.stacked, '一段里的几行排到一行里去了');
        assert(Math.abs(turn.base - turns[0].base) < 1);
        assert(turn.bars.length && turn.bars.every((bottom) => Math.abs(bottom - turn.base) < 4));
      }
    });

    for (const [where, options] of [['宽屏', DESKTOP], ['手机', PHONE]]) {
      await check(`图：条的长短照数画，写的数不叠、不出界，原来的表收在下面（${where}）`, options, '/explain.html', async (page) => {
        const [bars, beside, words, column] = await page.evaluate(() => {
          const boxes = (what) => [...document.querySelectorAll(what)].map((node) => node.getBoundingClientRect().toJSON());
          // 一整行宽的，量里面的字有多宽。
          const written = (what) => [...document.querySelectorAll(what)].map((node) => {
            const range = document.createRange(); range.selectNodeContents(node);
            return range.getBoundingClientRect().toJSON();
          });
          return [boxes('.sp:first-child u'), written('.sp > b, .sp > div > span, .sp > small'),
            boxes('.plot span, .plot em').filter((box) => box.width), boxes('.fig')[0]];
        });
        assert.deepEqual(bars.map((box) => Math.round(box.width / bars[2].width)), [88, 9, 1, 2]);
        // 三家的名字、剩多少，和头一家放不下、写在条下面的那一小块。
        assert.equal(beside.length, 7);
        assert(words.length >= 8, `只写了 ${words.length} 处`);
        for (const said of [beside, words]) {
          said.forEach((one, at) => {
            assert(one.left >= column.left - 1 && one.right <= column.right + 1, '字写到栏外去了');
            for (const two of said.slice(at + 1)) {
              assert(one.right <= two.left || two.right <= one.left || one.bottom <= two.top || two.bottom <= one.top, '两处字叠在一起');
            }
          });
        }
        assert.equal(await page.locator('.fig table:visible').count(), 0);
        await page.locator('.fig summary').first().click();
        assert.equal(await page.locator('.fig table:visible').count(), 1);
      });
    }
    await check('一圈：宽屏一排五环，手机上从上往下排', DESKTOP, '/explain.html', async (page) => {
      const spots = () => page.locator('.track li').evaluateAll((items) => items.map((item) => item.getBoundingClientRect().toJSON()));
      const wide = await spots();
      assert.equal(wide.length, 5);
      assert(wide.every((box, at) => !at || (box.left > wide[at - 1].right && Math.abs(box.top - wide[0].top) < 1)));
      await page.setViewportSize(PHONE.viewport);
      const slim = await spots();
      assert(slim.every((box, at) => !at || (box.top >= slim[at - 1].bottom - 1 && Math.abs(box.left - slim[0].left) < 1)));
    });

    await check('出处：悬停看，点开留着，一次一处，Esc 和点别处收起', DESKTOP, '/explain.html', async (page) => {
      const beside = await opened(page);
      const folded = page.locator('.q.f').first();
      await folded.hover(); await settle(page);
      assert.equal(await opened(page), beside + 1);
      await page.mouse.move(700, 5); await settle(page);
      assert.equal(await opened(page), beside);
      await folded.click(); await page.mouse.move(700, 5); await settle(page);
      assert.equal(await opened(page), beside + 1);
      await page.keyboard.press('Escape');
      assert.equal(await page.locator('.t:checked').count(), 0);
      await folded.click(); await page.locator('.q.f').nth(2).click();
      assert.equal(await page.locator('.t:checked').count(), 1);
      await page.locator('h1').click();
      assert.equal(await page.locator('.t:checked').count(), 0);
    });
    await check('出处：键盘走得到，空格打开，从里面按 Esc 回到那一处', DESKTOP, '/explain.html', async (page) => {
      const box = page.locator('.t').first();
      await box.focus(); await page.keyboard.press('Space');
      assert(await box.isChecked());
      const id = await box.getAttribute('id');
      await page.locator(`#${id} + .note a, #${id} ~ .note a`).first().focus();
      await page.keyboard.press('Escape');
      assert.equal(await page.evaluate(() => document.activeElement.id), id);
      assert.equal(await box.isChecked(), false);
    });
    await check('出处：手机上点一下在原处展开，再点收起', PHONE, '/explain.html', async (page) => {
      assert.equal(await opened(page), 0);
      await page.locator('.q').first().tap(); await page.locator('.q').nth(1).tap(); await settle(page);
      assert.equal(await opened(page), 2);
      await page.locator('.q').first().tap(); await settle(page);
      assert.equal(await opened(page), 1);
    });
    await check('以前的链接 /ask/7#c-2 到用到的原文那一段', DESKTOP, '/explain.html#c-2', async (page) => {
      await page.waitForURL(`${origin}/ask/7/passages#c-2`);
      assert(await page.locator('#c-2').isVisible());
    });

    // —— AI 整理 ——
    const now = (page) => page.locator('.made .now').innerText();
    for (const [where, options] of [['宽屏', DESKTOP], ['手机', PHONE], ['折叠屏展开', DUO]]) {
      await check(`AI 整理：按下去不离开搜索页，按钮换成进度，断线接着等，读完换成挑好的那一页（${where}）`, options, '/search?q=1', async (page) => {
        await page.locator('.ask').click();
        await page.locator('.made .now').waitFor();
        assert.equal(await now(page), '正在读找到的 240 段原文，分 5 批，读完 2 批');
        assert.deepEqual([new URL(page.url()).pathname, await page.locator('.offer').count(), await page.locator('.said').count()], ['/search', 0, 9]);
        assert.equal(await page.evaluate(() => document.activeElement.id), 'made');
        const wide = () => page.locator('.bar').evaluate((node) => parseFloat(getComputedStyle(node, '::before').width));
        const before = await wide();
        state.down = true; await page.waitForTimeout(500); state.down = false;
        state.step = 1;
        await page.locator('.made .now', { hasText: '从头再看一遍' }).waitFor();
        await page.waitForTimeout(700);
        assert(await wide() > before, '进度条没有往前走');
        state.step = 2;
        await page.waitForURL(`${origin}/ask/7`);
        assert.equal(await page.locator('.said').count(), 4);
        const seen = state.parts;
        await page.waitForTimeout(600);
        assert.equal(state.parts, seen, '读完了还在取');
      });
      await check(`AI 整理：往下看原文的时候读完，正读的那段不动，下面提一声（${where}）`, options, '/ask/7', async (page) => {
        const reading = page.locator('.said').nth(3);
        await reading.evaluate((node) => window.scrollTo({ top: node.getBoundingClientRect().top + window.scrollY - 90, behavior: 'instant' }));
        const top = () => reading.evaluate((node) => Math.round(node.getBoundingClientRect().top));
        const before = await top();
        state.step = 2;
        const ready = page.locator('.ready');
        await ready.waitFor();
        assert(Math.abs(await top() - before) < 2, `正读的那段从 ${before} 挪到了 ${await top()}`);
        assert((await page.title()).startsWith('整理好了：'));
        const box = await ready.boundingBox();
        assert(box.height >= 44 && box.x >= 0 && box.x + box.width <= options.viewport.width && box.y + box.height <= options.viewport.height);
        // 手机上不压着底部导航。
        const covered = await page.evaluate(([x, y]) => document.elementFromPoint(x, y).closest('.ready') !== null, [box.x + box.width / 2, box.y + box.height - 4]);
        assert(covered, '被别的东西挡住了');
        await ready.click();
        await page.waitForURL(`${origin}/ask/7`);
        await page.locator('.made-foot').waitFor();
      });
      await check(`AI 整理：小数字跳到那一段，前后文在原处展开，表格上面写着单位（${where}）`, options, '/made.html', async (page) => {
        assert.deepEqual(await page.locator('.lead .ref').allInnerTexts(), ['1', '3', '2', '4']);
        // 挨着的两个数字，点哪个是哪个。
        const hit = await page.locator('.lead .ref').evaluateAll((refs) => refs.map((ref) => {
          const box = ref.getBoundingClientRect();
          return document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2) === ref;
        }));
        assert.deepEqual(hit, [true, true, true, true]);
        await page.locator('.lead .ref', { hasText: '3' }).click();
        const third = page.locator('#p-3');
        const box = await third.boundingBox();
        assert(box.y > 0 && box.y < 400, `第 3 段停在 ${box.y}`);
        assert.deepEqual(await third.locator('.words p:visible').allInnerTexts(), ['（截至8月30日止年度，百万美元）']);
        assert.deepEqual((await third.locator('.figures tr:visible').allInnerTexts()).map((row) => row.trim().split(/\s+/)),
          [['2026年', '2025年'], ['会员费收入', '5,907', '5,323'], ['经营利润', '11,685', '10,383']]);
        // 开头说「赚的是会员费」，表里标出来的就是会员费那一行。
        assert.deepEqual(await third.locator('.figures tr:has(mark) th').allInnerTexts(), ['会员费收入']);
        const table = await third.locator('.figures').evaluate((node) => [node.scrollWidth, node.clientWidth]);
        assert(table[0] <= table[1], `三列以内要正好摆下：${table}`);
        // 财报的出处写全：讲哪一样、哪一期的在后半截，手机上也不截掉。
        const home = third.locator('.from a');
        assert((await home.innerText()).endsWith('毛利 › 全年比上年'));
        assert(await home.evaluate((node) => node.scrollWidth <= node.clientWidth), '财报的出处截掉了');
        assert.equal((await page.locator('.find').innerText()).includes('第 12 页'), false);
        const first = page.locator('#p-1');
        assert.equal(await first.locator('mark').innerText(), '商品本身几乎按成本价卖');
        assert.equal(await first.locator('.more').innerText(), '前后文');
        assert.equal(await first.locator('.rest:visible').count(), 0);
        await first.locator('.more').click();
        assert(await first.locator('.rest').first().isVisible());
        assert.equal(await first.locator('.more').innerText(), '收起');
      });
    }
    await check('AI 整理：折叠屏展开时开头和目录留在左边，点数字、点目录，右边换到那一处', DUO, '/made.html', async (page) => {
      const at = (selector) => page.locator(selector).evaluate((node) => { const box = node.getBoundingClientRect(); return [box.top, box.bottom, box.left, box.right].map(Math.round); });
      const steps = page.locator('.steps a');
      assert.deepEqual(await steps.allInnerTexts(), ['利润在会员费里', '货少，进价才压得下来']);
      assert.equal(await page.locator('.steps [aria-current]').innerText(), '利润在会员费里');
      const [, , left, right] = await at('.find-sheet');
      const [made, picks] = [await at('.made'), await at('.picks')];
      assert(made[2] === left && made[3] < picks[2] && picks[3] === right, `左边 ${made}，右边 ${picks}`);
      for (const [press, target] of [[page.locator('.lead .ref', { hasText: '2' }), '#p-2'], [steps.nth(0), '#g-1'], [steps.nth(1), '#g-2']]) {
        await press.tap(); await settle(page);
        const [top, bottom] = await at('.made');
        assert(top >= 0 && bottom <= DUO.viewport.height, `左边那一块滚走了：${top} 到 ${bottom}`);
        const [spot] = await at(target);
        assert(spot >= 0 && spot < DUO.viewport.height, `${target} 停在 ${spot}`);
      }
      assert.equal(await page.locator('.steps [aria-current]').innerText(), '货少，进价才压得下来');
      for (const other of [DESKTOP, PHONE]) {
        await page.setViewportSize(other.viewport);
        assert.equal(await page.locator('.steps').isVisible(), false);
      }
    });
    await check('AI 整理：今天问满了写原因，按钮留着；没有回音就照老办法交，编号一样', DESKTOP, '/search?q=1', async (page) => {
      state.limited = true;
      await page.locator('.ask').click();
      await page.locator('.made .alert', { hasText: '今天问满了' }).waitFor();
      assert.equal(await page.locator('.ask').getAttribute('aria-busy'), null);
      await page.locator('.ask').click(); await page.waitForTimeout(500);
      assert.deepEqual([await page.locator('.made').count(), state.posts.length], [1, 2]);
      Object.assign(state, { limited: false, down: true, posts: [] });
      await page.locator('.ask').click(); await page.waitForTimeout(700);
      assert.deepEqual(state.posts.map((post) => [post.part, post.q]), [[true, '合成公司怎么赚钱'], [false, '合成公司怎么赚钱']]);
      assert.equal(state.posts[0].nonce, state.posts[1].nonce);
    });
    await check('AI 整理：没读成的写原因，点「再来一遍」只交一次', DESKTOP, '/made-error.html', async (page) => {
      assert(await page.locator('.made .alert', { hasText: '合成的出错原因' }).isVisible());
      assert.equal(await page.locator('.said').count(), 9);
      await page.locator('.made button', { hasText: '再来一遍' }).dblclick(); await page.waitForTimeout(500);
      assert.deepEqual(state.posts.map((post) => post.pathname), ['/ask/7/retry']);
    });

    await check('搜索：回车先找原文，Shift 加回车换行，空着不搜，现成的一句连点两下只交一次', DESKTOP, '/search', async (page) => {
      const area = page.locator('#q');
      await area.press('Enter'); await settle(page);
      await area.fill('第一行'); await area.press('Shift+Enter'); await settle(page);
      assert.equal(state.searched.length, 1);
      await area.fill('合成问题'); await area.press('Enter'); await page.waitForURL(/q=/);
      // 没选的两栏、空着的日期不写进地址；搜原文不花钱，什么都没交给 AI。
      assert.deepEqual([state.searched.at(-1), state.posts], [{ q: '合成问题' }, []]);
      await page.goto(origin + '/search');
      await page.locator('#f-explain button').dblclick(); await page.waitForTimeout(500);
      assert.deepEqual(state.posts.map((post) => [post.form, post.slot_company]), [['explain', '泡泡玛特']]);
    });
    await check('搜索：换作者就重新找，自己选日期先出两个框', DESKTOP, '/search?q=1', async (page) => {
      await page.locator('select[name="who"]').selectOption('author:合成作者甲');
      await page.waitForURL(/who=/);
      assert.deepEqual(state.searched.at(-1), { q: '合成公司怎么赚钱', who: 'author:合成作者甲' });
      const asked = state.searched.length;
      assert.equal(await page.locator('.dates').isVisible(), false);
      await page.locator('select[name="when"]').selectOption('pick'); await settle(page);
      assert(await page.locator('.dates').isVisible());
      assert.equal(state.searched.length, asked, '还没填日期就重新找了');
      await page.locator('input[name="from"]').fill('2026-01-02');
      await page.locator('.dates button').click(); await page.waitForURL(/from=/);
      assert.deepEqual(state.searched.at(-1), { q: '合成公司怎么赚钱', when: 'pick', from: '2026-01-02' });
    });
    await check('搜索：折叠屏展开时框和按钮各占一行，原文一行两段，左右都用满', DUO, '/search?q=1', async (page) => {
      const box = (selector, at = 0) => page.locator(selector).nth(at).boundingBox();
      const [sheet, head, offer, first, second] = [await box('.find-sheet'), await box('.find-head'), await box('.offer'), await box('.said'), await box('.said', 1)];
      assert(head.height < 60 && offer.height < 60, `框高 ${head.height}，按钮高 ${offer.height}`);
      assert(first.y < 260 && Math.abs(first.y - second.y) < 1, `两段从 ${first.y}、${second.y} 开始`);
      assert(Math.abs(first.width - second.width) < 1 && Math.abs(first.x - sheet.x) < 1);
      assert(Math.abs(second.x + second.width - sheet.x - sheet.width) < 1);
      // 打开「读多少」，两个下拉框摆得下。
      await page.locator('.how summary').tap();
      assert(await page.locator('select[name="llm"]').isVisible());
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth), false);
    });
    await check('搜索：折叠屏合上时按钮和要读多久摆一行，点开是那两栏选项，选了快的写「一两分钟」', FOLDED, '/search?q=1', async (page) => {
      const box = (selector) => page.locator(selector).first().boundingBox();
      const how = page.locator('.how summary');
      const [ask, told, first] = [await box('.ask'), await how.boundingBox(), await box('.said .words')];
      assert(ask.height < 50 && Math.abs(ask.y - told.y) < 1 && told.x >= ask.x + ask.width, `按钮 ${JSON.stringify(ask)}，选项 ${JSON.stringify(told)}`);
      assert(first.y < 390, `第一段从 ${first.y} 开始`);
      assert.deepEqual([await page.locator('.ask').innerText(), await page.locator('.how .tight').innerText()], ['让 AI 挑最透的几段', '5 分钟左右']);
      await how.tap();
      assert(await page.locator('select[name="llm"]').isVisible() && await page.locator('.how .tight').isHidden());
      await page.locator('select[name="depth"]').selectOption('fast');
      await how.tap();
      assert.equal(await page.locator('.how .tight').innerText(), '一两分钟');
      // 和默认不一样的，下次打开就露着。
      await page.reload();
      assert(await page.locator('select[name="depth"]').isVisible());
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth), false);
    });
    for (const [where, options] of [['宽屏', DESKTOP], ['手机', PHONE], ['折叠屏展开', DUO]]) {
      await check(`搜索：长的在原处展开，正读着的那句不动，收起回到这一段（${where}）`, options, '/search?q=1', async (page) => {
        const item = page.locator('.said').nth(1);
        const key = item.locator('mark');
        assert.equal(await key.innerText(), '合成公司赚钱靠会员费，因为商品按成本价卖，会员才愿意每年续费');
        assert.equal(await item.locator('.rest:visible').count(), 0);
        // 只有一句的不用展开。
        assert.equal(await page.locator('.said').first().locator('.more').count(), 0);
        // 按下去那一刻那句在哪（按钮被底部导航挡着时，点之前页面会先滚一下）。
        await key.evaluate((node) => { window.addEventListener('click', () => { window.keyTop = node.getBoundingClientRect().top; }, true); });
        await item.locator('.more').click();
        const moved = await key.evaluate((node) => node.getBoundingClientRect().top - window.keyTop);
        assert(Math.abs(moved) < 2, `展开以后那一句挪了 ${moved}px`);
        assert(await item.locator('.rest').count() > 0 && await item.locator('.rest').first().isVisible());
        assert.equal(await item.locator('.more').innerText(), '收起');
        assert(await item.locator('.others').isVisible());
        await item.locator('.more').click();
        const box = await item.boundingBox();
        assert(box.y > -2 && box.y < options.viewport.height, `收起以后停在 ${box.y}`);
        assert.equal(await item.locator('.more').getAttribute('aria-expanded'), 'false');
      });
    }
    await check('搜索：从文章回来还在原来的地方，次序变了也认得哪一段开着；后退也一样', DESKTOP, '/search?q=1', async (page) => {
      const long = page.locator('.said', { hasText: '《长的一篇》' });
      const opened = () => page.locator('.said.open').evaluateAll((items) => items.map((item) => item.querySelector('.from a').getAttribute('href')));
      const leave = async () => {
        await long.locator('.from a').scrollIntoViewIfNeeded();
        const y = await page.evaluate(() => window.scrollY);
        await long.locator('.from a').click(); await page.waitForURL(/articles/);
        return y;
      };
      await long.locator('.more').click();
      const y = await leave();
      const back = page.locator('.back-search');
      assert.equal(await back.innerText(), '返回搜索结果');
      await page.goBack(); await page.waitForURL(/search/); await settle(page);
      assert.deepEqual(await opened(), ['/articles/2?chunk=0']);
      assert(Math.abs(await page.evaluate(() => window.scrollY) - y) < 2);
      await leave();
      state.moved = true;
      await back.click(); await page.waitForURL(/search/); await settle(page);
      assert.deepEqual(await opened(), ['/articles/2?chunk=0']);
    });
    await check('搜索：按了才交给 AI，连点两下只交一次，读多少记住', DESKTOP, '/search?q=1', async (page) => {
      assert.equal(await page.locator('select[name="depth"]').isVisible(), false);
      await page.locator('.how summary').click();
      await page.locator('select[name="depth"]').selectOption('fast');
      await page.locator('.ask').dblclick(); await page.waitForTimeout(500);
      assert.deepEqual(state.posts.map((post) => [post.pathname, post.q, post.depth]), [['/ask', '合成公司怎么赚钱', 'fast']]);
      await page.goto(origin + '/search?q=1');
      assert.equal(await page.locator('select[name="depth"]').inputValue(), 'fast');
      assert(await page.locator('select[name="depth"]').isVisible(), '改过的要露着');
    });
    await check('现成的问法：填空点进去清空、离开放回，改了按改的交', DESKTOP, '/search', async (page) => {
      const blank = page.locator('#f-explain input[name="slot_company"]');
      await blank.click();
      assert.equal(await blank.inputValue(), '');
      await page.locator('h1').click();
      assert.equal(await blank.inputValue(), '泡泡玛特');
      await blank.click(); await blank.pressSequentially('另一家'); await blank.press('Enter'); await page.waitForTimeout(500);
      assert.equal(state.posts[0].slot_company, '另一家');
    });
    await check('现成的问法：和谁比空着的时候提示一直在，空着不交', PHONE, '/home-company.html', async (page) => {
      const other = page.locator('#f-compare input[name="slot_b"]');
      const seen = () => other.evaluate((node) => [node.value, node.placeholder, node.scrollWidth <= node.clientWidth + 1]);
      assert.deepEqual(await seen(), ['', '另一家', true]);
      await other.tap(); await page.locator('h1').tap();
      assert.deepEqual(await seen(), ['', '另一家', true]);
      await page.locator('#f-compare button').tap(); await page.waitForTimeout(400);
      assert.equal(state.posts.length, 0);
      await other.fill('山姆'); await other.press('Enter'); await page.waitForTimeout(500);
      assert.deepEqual(state.posts.map((post) => [post.slot_a, post.slot_b]), [['合成公司', '山姆']]);
    });
    // —— 文章页 ——
    // 在正文里选中从 from 到 to 的字（可以跨标签），像鼠标放开、手指抬起那样告诉页面。
    const select = (page, from, to) => page.evaluate(([start, end]) => {
      const walker = document.createTreeWalker(document.querySelector('.reader'), NodeFilter.SHOW_TEXT);
      const range = document.createRange();
      let begun = false;
      while (walker.nextNode()) {
        const node = walker.currentNode;
        const at = begun ? -1 : node.data.indexOf(start);
        if (at >= 0) { range.setStart(node, at); begun = true; }
        const last = begun ? node.data.indexOf(end) : -1;
        if (last >= 0) { range.setEnd(node, last + end.length); break; }
      }
      window.scrollTo({ top: window.scrollY + range.getBoundingClientRect().top - window.innerHeight * 0.4, behavior: 'instant' });
      const selection = window.getSelection();
      selection.removeAllRanges(); selection.addRange(range);
      document.dispatchEvent(new PointerEvent('pointerup', { bubbles: true }));
    }, [from, to]);
    const shown = (page) => page.locator('.tools button:visible').allTextContents();
    const top = (locator) => locator.evaluate((node) => Math.round(node.getBoundingClientRect().top + window.scrollY));

    await check('文章页：选中一句出三个按钮，回答写在那一句右边，写着的时候接着取', DESKTOP, '/articles/1', async (page) => {
      state.note = 'running';
      await select(page, '第18段。', '第18段。会员费占了利润的大头，');
      await page.locator('.tools').waitFor();
      assert.deepEqual(await shown(page), ['解释这句', '以前也这么说吗', '谁不同意']);
      await page.locator('.tools button').first().click();
      const note = page.locator('.ans', { hasText: '这句说的是什么' }).last();
      await note.locator('[role="status"]', { hasText: '正在写' }).waitFor();
      assert.deepEqual([state.posts[0].form, state.posts[0].slots, state.posts[0].article],
        ['line', { line: '第18段。会员费占了利润的大头，' }, 1]);
      assert(/^[\w-]{8,64}$/.test(state.posts[0].request_id));
      assert.equal(await page.locator('.tools').isVisible(), false);
      state.down = true; await page.waitForTimeout(400); state.down = false;
      state.note = 'done';
      await note.locator('.src').waitFor();
      const line = page.locator('.prose > p', { hasText: '第18段。' });
      const [spot, wanted] = [await top(note), await top(line)];
      assert(Math.abs(spot - wanted) < 12, `没有和那一句对齐：${spot}，那一句在 ${wanted}`);
      const [left, right] = [await note.boundingBox(), await line.boundingBox()];
      assert(left.x > right.x + right.width, '没有放在正文右边');
      // 页面上以前问过的几条这时也在取，只数刚问的这一条。
      const mine = Number((await note.getAttribute('id')).slice('a-'.length));
      const times = () => state.fetched.filter((id) => id === mine).length;
      const asked = times();
      assert(asked > 1, `写着的时候没有接着取：${state.fetched}`);
      await page.waitForTimeout(500);
      assert.equal(times(), asked, '写好了还在取');
      // 接着换个问法问同一句：排在下面，不压着上一条。
      await note.locator('.more button', { hasText: '谁不同意' }).click();
      const second = page.locator('.ans', { hasText: '别人怎么看' }).last();
      await second.locator('.src').waitFor();
      assert.equal(state.posts[1].form, 'against');
      const first = await note.boundingBox();
      assert((await second.boundingBox()).y >= first.y + first.height);
      assert.equal(await page.locator('.ans .more').count(), 2, '每一句只在最后一条下面留「接着问」');
    });
    await check('文章页：选中的字跨着加粗也对得上，问过的摆回原处，对不上的留着链接', DESKTOP, '/articles/1', async (page) => {
      const paragraph = page.locator('.prose > p', { hasText: '前面半句。' });
      const old = page.locator('#a-21');
      await old.locator('.src').waitFor();
      // 同一句问过两次：先问的在上面，两条不叠在一起，「接着问」只在最后一条。
      const first = page.locator('#a-20');
      await first.locator('.src').waitFor();
      assert(Math.abs(await top(first) - await top(paragraph)) < 40);
      const [above, below] = [await first.boundingBox(), await old.boundingBox()];
      assert(below.y >= above.y + above.height, `${below.y} 压着 ${above.y + above.height}`);
      assert.equal(await first.locator('.more').count(), 0);
      assert.deepEqual(await old.locator('.more button').allTextContents(), ['以前也这么说吗']);
      assert(await page.locator('#a-22').isVisible());
      assert.deepEqual(await page.locator('.asked a').allTextContents(), ['这句说的是什么：后来改掉了的一句话。', '以前问的']);
      // 同一句同一个问法不再问一遍。
      await select(page, '每卖出一单', '所以要靠会员费补回来，');
      await page.locator('.tools button', { hasText: '谁不同意' }).click(); await settle(page);
      assert.equal(state.posts.length, 0);
      const gaps = await page.evaluate(() => [...document.querySelectorAll('.prose > p')].slice(1).map((node) => getComputedStyle(node).marginTop));
      assert.equal(new Set(gaps).size, 1, `插进去以后段距变了：${gaps}`);
    });
    await check('文章页：图没下来以前也占着位置，上面的正文变长了按钮跟着那一句走', DESKTOP, '/articles/1', async (page) => {
      const waiting = await page.evaluate(() => {
        const add = (html) => { const line = document.createElement('p'); line.innerHTML = html; document.querySelector('.prose').prepend(line); return line.firstElementChild; };
        const size = (image) => { const box = image.getBoundingClientRect(); return [Math.round(box.width), Math.round(box.height)]; };
        return [add('<img alt="" src="/none.png" width="300" height="150" style="--w:300px">'),
          add('<img alt="" src="/none.png" width="1080" height="720" style="--w:1080px">')].map(size);
      });
      assert.deepEqual(waiting[0], [300, 150]);
      assert(waiting[1][0] > 600 && Math.abs(waiting[1][1] / waiting[1][0] - 2 / 3) < 0.01, `${waiting[1]}`);
      await select(page, '第18段。', '第18段。会员费占了利润的大头，');
      const apart = async () => (await top(page.locator('.tools'))) - (await top(page.locator('.prose > p', { hasText: '第18段。' })));
      const before = await apart();
      await page.evaluate(() => { document.querySelector('.prose > p').style.paddingBottom = '400px'; });
      await settle(page);
      assert(Math.abs((await apart()) - before) < 2, `按钮离那一句 ${before}，正文变长以后 ${await apart()}`);
    });
    await check('文章页：选得太短按一个词问，太长说明原因', DESKTOP, '/articles/1', async (page) => {
      await select(page, '会员费占了', '会员费占了');
      assert.deepEqual(await shown(page), ['这是什么意思']);
      await page.locator('.tools button:visible').click();
      await page.locator('.ans', { hasText: '「会员费占了」在这里是什么意思？' }).locator('.src').waitFor();
      assert.equal(state.posts[0].slots.beside.startsWith('第1段。'), true);
      await select(page, '第5段。', '第20段。会员费');
      assert.deepEqual(await shown(page), []);
      assert(await page.locator('.tools', { hasText: '一次最多 400 字' }).isVisible());
      await page.keyboard.press('Escape');
      assert.equal(await page.locator('.tools').isVisible(), false);
    });
    await check('文章页：底下的框读到哪问到哪，往下读收起，往回滚出来，问满了写原因', DESKTOP, '/articles/1', async (page) => {
      const dock = page.locator('.dock');
      await page.mouse.move(600, 400);
      await page.mouse.wheel(0, 900); await page.waitForTimeout(350);
      assert(await dock.evaluate((node) => node.classList.contains('away')));
      await page.mouse.wheel(0, -120); await page.waitForTimeout(350);
      assert.equal(await dock.evaluate((node) => node.classList.contains('away')), false);
      state.limited = true;
      await page.locator('#dock-q').fill('会员费会不会涨');
      await page.locator('#dock-q').press('Enter');
      const note = page.locator('.ans', { hasText: '会员费会不会涨' });
      await note.locator('.wait', { hasText: '今天问满了，3 小时后能再问。' }).waitFor();
      assert.equal((await note.innerText()).includes('先看找到的原文'), false);
      assert.equal(state.posts[0].form, 'here');
      assert(/^第\d+段。/.test(state.posts[0].slots.beside));
      assert.equal(await page.locator('#dock-q').inputValue(), '');
      state.limited = false;
      await page.locator('.rows a[data-ask]').click();
      await page.locator('.askthis .ans .src').waitFor();
      assert.deepEqual(state.posts[1].slots, { question: '这篇讲的是什么道理？' });
    });
    await check('文章页：没写成的可以再来一遍，不离开这一页', DESKTOP, '/articles/1', async (page) => {
      state.note = 'error';
      await select(page, '第12段。', '第12段。会员费占了利润的大头，');
      await page.locator('.tools button').first().click();
      const note = page.locator('.ans', { hasText: '这句说的是什么' }).last();
      await note.locator('button', { hasText: '再来一遍' }).waitFor();
      state.note = 'done';
      await note.locator('button', { hasText: '再来一遍' }).click();
      await note.locator('.src').waitFor();
      assert.equal(state.posts[1].pathname, '/ask/31/retry');
      assert(page.url().endsWith('/articles/1'));
    });
    await check('文章页：手机上按钮出在底下的框里，回答跟在那一段后面，以前问过的先收着', PHONE, '/articles/1', async (page) => {
      const old = page.locator('#a-21');
      assert.equal(await old.evaluate((node) => node.open), false);
      const paragraph = page.locator('.prose > p', { hasText: '前面半句。' });
      assert.deepEqual(await paragraph.evaluate((node) => [node.nextElementSibling.id, node.nextElementSibling.nextElementSibling.id]),
        ['a-20', 'a-21']);
      await old.locator('summary').tap(); await old.locator('.src').waitFor();
      await select(page, '第12段。', '第12段。会员费占了利润的大头，');
      await page.locator('.dock.picking .tools').waitFor();
      assert.equal(await page.locator('#dock-q').isVisible(), false);
      for (const box of await page.locator('.tools button:visible').all()) assert((await box.boundingBox()).height >= 44);
      await page.locator('.tools button').first().tap();
      const note = page.locator('.ans', { hasText: '这句说的是什么' }).last();
      await note.locator('.src').waitFor();
      assert(await page.locator('.prose > p', { hasText: '第12段。' }).evaluate((node) => node.nextElementSibling.matches('.ans')));
      assert(await page.locator('#dock-q').isVisible());
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true);
      await page.screenshot({ path: path.join(directory, 'article-phone.png') });
    });
    await check('文章页：中英对照里也能问，宽窄来回变位置跟着变', DESKTOP, '/article-pairs.html', async (page) => {
      await select(page, '第3段。', '第3段。会员费占了利润的大头，');
      await page.locator('.tools button').first().click();
      const note = page.locator('.ans', { hasText: '这句说的是什么' }).last();
      await note.locator('.src').waitFor();
      const pair = page.locator('#p-3');
      assert(await pair.evaluate((node) => node.nextElementSibling.matches('.ans')));
      assert((await note.boundingBox()).x > (await pair.boundingBox()).x + 600);
      await page.setViewportSize({ width: 900, height: 900 }); await settle(page);
      assert(Math.abs((await note.boundingBox()).x - (await pair.boundingBox()).x) < 2);
      await page.setViewportSize(DESKTOP.viewport); await settle(page);
      assert((await note.boundingBox()).x > (await pair.boundingBox()).x + 600);
    });
    await check('文章页：从「问过的」点过来，直接到那一条', PHONE, '/articles/1#a-22', async (page) => {
      const note = page.locator('#a-22');
      await note.locator('.src').waitFor();
      const box = await note.boundingBox();
      assert(box.y >= 0 && box.y < PHONE.viewport.height, `停在 ${box.y}`);
    });

    await check('没有脚本：搜索、交给 AI、出处照样能用，长的直接摆全文', { ...DESKTOP, javaScriptEnabled: false }, '/search', async (page) => {
      await page.locator('#q').fill('合成问题'); await page.locator('.find-box button').click(); await page.waitForURL(/q=/);
      assert.equal(state.searched.at(-1).q, '合成问题');
      assert.equal(await page.locator('.more:visible').count(), 0);
      assert(await page.locator('.said').nth(1).locator('.rest').first().isVisible());
      assert(await page.locator('.dates').isVisible());
      await page.locator('.ask').click(); await page.waitForTimeout(500);
      assert.deepEqual([state.posts[0].pathname, state.posts[0].q], ['/ask', '合成公司怎么赚钱']);
      await page.goto(origin + '/explain.html');
      const beside = await opened(page);
      await page.locator('.q.f').first().click(); await page.mouse.move(700, 5); await settle(page);
      assert.equal(await opened(page), beside + 1);
      await page.goto(origin + '/ask/7');
      assert.equal(await page.locator('meta[http-equiv="refresh"]').count(), 1);
      await page.goto(origin + '/articles/1'); state.posts = [];
      assert.equal(await page.locator('.asked a').count(), 5);
      assert.equal(await page.locator('.tools').isVisible(), false);
      await page.locator('#dock-q').fill('合成问题'); await page.locator('.dock .send').click(); await page.waitForTimeout(500);
      assert.deepEqual([state.posts[0].pathname, state.posts[0].q, state.posts[0].article], ['/ask', '合成问题', '1']);
    });
  } finally { await browser.close(); server.close(); }
  await fs.writeFile(path.join(directory, 'browser-results.json'), JSON.stringify(results, null, 2));
  for (const item of results) console.log(item.passed ? '通过' : '没过', item.name, item.error || '');
  console.log(directory);
  assert(results.every((item) => item.passed), '有没过的');
})().catch((error) => { console.error(error.message); process.exitCode = 1; });
