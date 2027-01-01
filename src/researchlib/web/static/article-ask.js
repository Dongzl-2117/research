// 文章页的提问：选中一句，或者在底下的框里写一句，回答写在那一句旁边。
// 宽屏放在右边空白处、和那一句对齐，窄屏跟在那一段后面。以前问过的，打开文章时摆回当时那一句旁边。
// 没有它也能用：框照常提交，「问这篇」和问过的都是链接。
(() => {
  'use strict';
  const page = document.querySelector('.reading');
  const dock = page && page.querySelector('.dock');
  if (!dock) return;

  const article = page.dataset.article;
  const list = page.querySelector('.askthis');
  const tools = page.querySelector('.tools');
  const input = dock.querySelector('textarea');
  const bodies = [...page.querySelectorAll('.reader .prose')];
  const wide = window.matchMedia('(min-width: 1160px)');
  const touch = window.matchMedia('(pointer: coarse)');
  // 选中不到 8 个字的当一个词问；一次最多 400 字（ask_forms.CLAIM_CHARS）；记下正读到的那一段开头 80 个字（BESIDE_CHARS）。
  const WORD = 8;
  const LONGEST = 400;
  const BESIDE = 80;
  const GAP = 30;

  // —— 正文里的字：不管空白，一句话跨着几个标签也找得到 ——

  const squash = (text) => (text || '').replace(/\s+/g, '');
  const tidy = (text) => (text || '').replace(/\s+/g, ' ').trim();

  function texts(root) {
    return document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
      acceptNode: (node) => (node.parentElement.closest('.ans') ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
    });
  }

  let known = null;
  function index() {
    if (known) return known;
    const nodes = [];
    let text = '';
    bodies.forEach((body) => {
      const walker = texts(body);
      while (walker.nextNode()) {
        const plain = squash(walker.currentNode.data);
        if (!plain) continue;
        nodes.push({ node: walker.currentNode, at: text.length });
        text += plain;
      }
    });
    known = { nodes, text };
    return known;
  }

  function spot(at, after) {
    const { nodes } = index();
    let low = 0;
    let high = nodes.length - 1;
    while (low < high) {
      const middle = (low + high + 1) >> 1;
      if (nodes[middle].at <= at) low = middle;
      else high = middle - 1;
    }
    const { node, at: start } = nodes[low];
    let left = at - start;
    for (let offset = 0; offset < node.data.length; offset += 1) {
      if (/\s/.test(node.data[offset])) continue;
      if (!left) return [node, after ? offset + 1 : offset];
      left -= 1;
    }
    return [node, node.data.length];
  }

  function find(text) {
    const wanted = squash(text);
    if (wanted && !index().text.includes(wanted)) known = null;  // 财报里折着的章节打开以后，字多了，重新数
    const at = wanted ? index().text.indexOf(wanted) : -1;
    if (at < 0) return null;
    const range = document.createRange();
    range.setStart(...spot(at, false));
    range.setEnd(...spot(at + wanted.length - 1, true));
    return range;
  }

  function block(node) {
    const from = node.nodeType === Node.ELEMENT_NODE ? node : node.parentElement;
    return from.closest('.bilingual > *') || from.closest('.fold > :not(summary)') || from.closest('.prose > *') || from.closest('.prose');
  }

  // 正文从上到下的一段一段。财报里折着的章节，打开了的算里面的各段。
  const blocks = (body) => [...body.children].flatMap((one) => (one.matches('.fold[open]') ? [...one.children].slice(1) : one));

  // 选中的字：只算正文里的，标题、旁边的回答不算。连点三下会多选到下一段开头，去掉头尾的空白。
  function picked() {
    const selection = window.getSelection();
    if (!selection || selection.isCollapsed || !selection.rangeCount) return null;
    const whole = selection.getRangeAt(0);
    const parts = [];
    bodies.filter((body) => whole.intersectsNode(body)).forEach((body) => {
      const walker = texts(body);
      while (walker.nextNode()) {
        const node = walker.currentNode;
        if (!whole.intersectsNode(node)) continue;
        const from = node === whole.startContainer ? whole.startOffset : 0;
        const to = node === whole.endContainer ? whole.endOffset : node.data.length;
        if (node.data.slice(from, to).trim()) parts.push({ node, from, to });
      }
    });
    if (!parts.length) return null;
    const first = parts[0];
    const last = parts[parts.length - 1];
    first.from += first.node.data.slice(first.from, first.to).search(/\S/);
    last.to -= last.node.data.slice(last.from, last.to).match(/\s*$/)[0].length;
    const line = parts.map((part, order) => {
      const joined = order && block(part.node) !== block(parts[order - 1].node) ? ' ' : '';
      return joined + part.node.data.slice(part.from, part.to);
    }).join('');
    const range = document.createRange();
    range.setStart(first.node, first.from);
    range.setEnd(last.node, last.to);
    return { line: tidy(line), range };
  }

  // 正读到的那一段：窗口上面三分之一多一点的地方。读完了就是最后一段。
  function reading() {
    const eye = window.innerHeight * 0.38;
    let last = null;
    for (const body of bodies) {
      if (body.matches('.bilingual-en') && body.parentElement.querySelector('.bilingual-zh')) continue;
      for (const child of blocks(body)) {
        if (child.matches('.ans') || squash(child.textContent).length < WORD) continue;
        last = child;
        if (child.getBoundingClientRect().bottom >= eye) return child;
      }
    }
    return last;
  }

  const opening = (element) => tidy(element ? element.textContent : '').slice(0, BESIDE).trim();

  // —— 画线：问过的那一句，和鼠标停在回答上时对着的那一句 ——

  const paint = window.CSS && CSS.highlights && window.Highlight ? { asked: new Highlight(), now: new Highlight() } : null;
  if (paint) {
    CSS.highlights.set('asked', paint.asked);
    CSS.highlights.set('asked-now', paint.now);
    paint.now.priority = 1;
  }

  // —— 旁边的回答 ——

  // 按正文的先后排：{ el, said, kind, title, line, range, id }。range 是空的，说的是整篇，放在「问这篇」下面。
  const notes = [];

  function earlier(one, other) {
    return one.range.compareBoundaryPoints(Range.START_TO_START, other.range) <= 0;
  }

  function add({ kind, title, line = '', range = null, open = true }) {
    const el = document.createElement('details');
    el.className = 'ans askp';
    el.open = open;
    const summary = document.createElement('summary');
    const heading = document.createElement('h3');
    const said = document.createElement('div');
    heading.textContent = title;
    summary.append(heading);
    el.append(summary, said);
    const note = { el, said, kind, title, line, range, id: '', shown: '', misses: 0 };
    // 同一句问了几种，「接着问」只留在最后一条下面。
    notes.filter((other) => line && other.line === line).forEach((other) => other.more && other.more.remove());
    if (range) {
      const at = notes.findIndex((other) => other.range && !earlier(other, note));
      notes.splice(at < 0 ? notes.length : at, 0, note);
      settle(note);
      if (paint && line) paint.asked.add(range);
      if (paint && line) {
        el.addEventListener('pointerenter', () => paint.now.add(range));
        el.addEventListener('pointerleave', () => paint.now.delete(range));
      }
    } else {
      notes.push(note);
      list.append(el);
    }
    grown.observe(el);
    return note;
  }

  // 插在那一句所在的段落后面。后一段原来的上边距记下来：多了一个兄弟，正文的段距规则会认错。
  function settle(note) {
    const home = block(note.range.endContainer);
    if (home.matches('.prose')) {
      home.append(note.el);
      return;
    }
    let before = home.nextElementSibling;
    while (before && before.matches('.ans')) {
      const other = notes.find((item) => item.el === before);
      if (!other || !earlier(other, note)) break;
      before = before.nextElementSibling;
    }
    let next = before;
    while (next && next.matches('.ans')) next = next.nextElementSibling;
    if (next && !next.style.marginTop) next.style.marginTop = getComputedStyle(next).marginTop;
    home.parentElement.insertBefore(note.el, before);
  }

  // 宽屏：每一条和它那一句对齐，前一条太长就往下让。
  let queued = 0;
  function arrange() {
    window.cancelAnimationFrame(queued);
    queued = 0;
    const placed = notes.filter((note) => note.range);
    if (!wide.matches || !placed.length) {
      placed.forEach((note) => note.el.style.removeProperty('top'));
      page.style.removeProperty('min-height');
      return;
    }
    const top = page.getBoundingClientRect().top;
    const wants = placed.map((note) => {
      const line = note.range.getClientRects()[0] || block(note.range.startContainer).getBoundingClientRect();
      return { note, at: line.top - top - 2, height: note.el.offsetHeight };
    });
    let floor = list ? list.getBoundingClientRect().bottom - top + GAP : 0;
    wants.forEach(({ note, at, height }) => {
      const y = Math.round(Math.max(at, floor));
      note.el.style.top = `${y}px`;
      floor = y + height + GAP;
    });
    page.style.minHeight = `${Math.ceil(floor)}px`;
  }
  function later() {
    if (!queued) queued = window.requestAnimationFrame(() => { arrange(); seat(); });
  }
  const grown = new ResizeObserver(later);
  grown.observe(page.querySelector('.reader-grid'));
  if (list) grown.observe(list);
  wide.addEventListener('change', later);

  function show(note) {
    note.el.open = true;
    arrange();
    note.el.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }

  function say(note, text, waiting) {
    const line = document.createElement('p');
    line.className = 'wait';
    if (waiting) line.setAttribute('role', 'status');
    line.textContent = text;
    note.said.replaceChildren(line);
    note.shown = '';
  }

  function button(label, act) {
    const node = document.createElement('button');
    node.type = 'button';
    node.textContent = label;
    node.addEventListener('click', act);
    return node;
  }

  // 问完一句，可以接着对同一句换个问法。
  function offerMore(note) {
    const last = notes.filter((other) => note.line && other.line === note.line).pop();
    if (last !== note || (note.more && note.more.isConnected)) return;
    const left = [...tools.querySelectorAll('button[data-title]')].filter((item) => !same(item.dataset.kind, note.line));
    if (!left.length) return;
    const more = document.createElement('p');
    more.className = 'more';
    left.forEach((item) => more.append(button(item.textContent, () => {
      ask(item.dataset.kind, item.dataset.title, { line: note.line }, note.range);
    })));
    note.more = more;
    note.el.append(more);
  }

  function same(kind, text) {
    return notes.find((note) => note.kind === kind && squash(note.line || note.title) === squash(text));
  }

  // —— 问 ——

  function ask(kind, title, slots, range) {
    const asked = kind === 'here' ? !slots.beside && same(kind, slots.question) : same(kind, slots.line);
    if (asked) {
      show(asked);
      return;
    }
    const note = add({ kind, title, line: slots.line, range });
    const name = window.crypto && crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
    note.request = { form: kind, slots, article: Number(article), request_id: name };
    say(note, '正在检索原文', true);
    show(note);
    post(note);
  }

  async function post(note) {
    let data = null;
    try {
      const response = await fetch('/api/v1/ask', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify(note.request),
      });
      data = await response.json();
    } catch (error) {
      say(note, '网络中断，提问未发送。');
      const again = button('重试', () => { say(note, '正在检索原文', true); post(note); });
      again.className = 'plain';
      note.said.append(again);
      return;
    }
    if (data.id) {
      note.id = String(data.id);
      note.el.id = `a-${note.id}`;
      load(note);
      return;
    }
    const why = typeof data.error === 'string' ? data.error : (data.error && data.error.message) || data.detail;
    // 次数满了、问不了模型时，接口还附着找到的原文；这里地方小，只说原因。
    say(note, String(why || 'AI 问答暂时不可用。').replace(/[，。]可先查看相关原文。$/, '。'));
  }

  async function load(note) {
    note.asked = true;
    let wait = 2500;
    try {
      const response = await fetch(`/ask/${note.id}/note`, { headers: { Accept: 'text/html' }, cache: 'no-store' });
      if (!response.ok) throw new Error(String(response.status));
      const html = await response.text();
      const status = response.headers.get('X-Answer-Status');
      note.misses = 0;
      if (html !== note.shown) {
        const open = [...note.said.querySelectorAll('.t:checked')].map((box) => box.id);
        note.said.innerHTML = html;
        open.forEach((id) => { const box = document.getElementById(id); if (box) box.checked = true; });
        note.shown = html;
      }
      if (status !== 'running') {
        if (status === 'done') offerMore(note);
        return;
      }
    } catch (error) {
      note.misses += 1;
      if (note.misses > 12) {
        say(note, '加载失败，请刷新页面。');
        return;
      }
      wait = Math.min(20000, 3000 * note.misses);
    }
    window.setTimeout(() => load(note), document.hidden ? Math.max(wait, 10000) : wait);
  }

  // 「再来一遍」不离开这一页。
  page.addEventListener('submit', async (event) => {
    const el = event.target.closest('.ans');
    const note = el && notes.find((item) => item.el === el);
    if (!note) return;
    event.preventDefault();
    say(note, '正在检索原文', true);
    try { await fetch(event.target.action, { method: 'POST', redirect: 'manual' }); } catch (error) { /* 接着取，取到什么显示什么 */ }
    load(note);
  });

  // 出处就在这一篇里的，滚过去看，不重新打开这一页。
  page.addEventListener('click', (event) => {
    const link = event.target.closest('.ans a[href]');
    if (!link || event.metaKey || event.ctrlKey || event.shiftKey) return;
    const said = link.querySelector('.say');
    if (link.pathname.replace(/\/(zh|original)$/, '') !== `/articles/${article}` || !said) return;
    const range = find(said.textContent.replace(/……$/, ''));
    if (!range) return;
    event.preventDefault();
    const rect = range.getBoundingClientRect();
    window.scrollTo({ top: window.scrollY + rect.top - window.innerHeight * 0.35, behavior: 'smooth' });
    if (paint) {
      paint.now.add(range);
      window.setTimeout(() => paint.now.delete(range), 2600);
    }
  });

  // —— 选中一句 ——

  let current = null;
  let held = false;

  function hide() {
    current = null;
    tools.hidden = true;
    dock.classList.remove('picking');
  }

  function offer() {
    const found = picked();
    const size = found ? squash(found.line).length : 0;
    if (size < 2) {
      hide();
      return;
    }
    current = found;
    tools.classList.toggle('word', size < WORD);
    tools.classList.toggle('long', found.line.length > LONGEST);
    tools.hidden = false;
    if (touch.matches) {
      // 手机上选中的字旁边有系统自己的菜单，几个按钮放到底下的框里。
      dock.classList.add('picking');
      dock.classList.remove('away');
      return;
    }
    seat();
  }

  // 按钮挨着选中的那一句。图下完了、窗口变宽了，正文会挪，跟着再放一次。
  function seat() {
    if (!current || touch.matches) return;
    const rects = current.range.getClientRects();
    if (!rects.length) return;
    const last = rects[rects.length - 1];
    const base = page.getBoundingClientRect();
    const column = block(current.range.endContainer).getBoundingClientRect();
    const x = Math.max(column.left, Math.min(last.left, column.right - tools.offsetWidth));
    const below = last.bottom + tools.offsetHeight + 22 < window.innerHeight;
    const y = below ? last.bottom + 10 : rects[0].top - tools.offsetHeight - 10;
    tools.style.left = `${Math.round(x - base.left)}px`;
    tools.style.top = `${Math.round(y - base.top)}px`;
  }

  function park() {
    (touch.matches ? dock : page).append(tools);
    tools.removeAttribute('style');
    hide();
  }
  park();
  touch.addEventListener('change', park);

  // 点按钮时别让选中的字散掉。
  tools.addEventListener('pointerdown', (event) => {
    held = true;
    event.preventDefault();
  });
  tools.addEventListener('click', (event) => {
    held = false;
    const pressed = event.target.closest('button');
    if (!pressed || !current) return;
    const { line, range } = current;
    window.getSelection().removeAllRanges();
    hide();
    if (pressed.dataset.kind !== 'here') {
      ask(pressed.dataset.kind, pressed.dataset.title, { line }, range);
      return;
    }
    const question = `「${line}」的含义是什么？`;
    ask('here', question, { question, beside: opening(block(range.startContainer)) }, range);
  });

  let settled = 0;
  document.addEventListener('selectionchange', () => {
    const selection = window.getSelection();
    const empty = !selection || selection.isCollapsed;
    if (!empty && !touch.matches) return;
    window.clearTimeout(settled);
    settled = window.setTimeout(() => {
      if (held) held = false;
      else if (touch.matches) offer();
      else if (window.getSelection().isCollapsed) hide();
    }, touch.matches ? 260 : 0);
  });
  document.addEventListener('pointerup', (event) => {
    if (!touch.matches && !tools.contains(event.target)) window.setTimeout(offer, 0);
  });
  document.addEventListener('keyup', (event) => {
    if (event.key === 'Escape') hide();
    else if (event.shiftKey || event.key === 'Shift') offer();
  });

  // —— 底下的框 ——

  dock.addEventListener('submit', (event) => {
    event.preventDefault();
    const question = tidy(input.value);
    if (!question) return;
    const near = reading();
    input.value = '';
    input.blur();
    const beside = opening(near);
    const range = beside ? find(beside) : null;
    ask('here', question, range ? { question, beside } : { question }, range);
  });
  input.addEventListener('keydown', (event) => {
    if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return;
    event.preventDefault();
    dock.requestSubmit();
  });

  if (list) {
    list.addEventListener('click', (event) => {
      const row = event.target.closest('a[data-ask]');
      if (!row || event.metaKey || event.ctrlKey) return;
      event.preventDefault();
      ask('here', row.dataset.ask, { question: row.dataset.ask }, null);
    });
  }

  // 往下读时收起来，往回滚一点、读到末尾就出来。正在写字、正选着一句时不收。
  let was = window.scrollY;
  window.addEventListener('scroll', () => {
    const y = window.scrollY;
    if (Math.abs(y - was) < 10) return;
    const end = y + window.innerHeight > document.documentElement.scrollHeight - 160;
    const busy = document.activeElement === input || input.value || dock.classList.contains('picking');
    dock.classList.toggle('away', y > was && y > 160 && !end && !busy);
    was = y;
  }, { passive: true });

  // —— 以前问过的摆回去 ——

  const near = new IntersectionObserver((entries) => {
    entries.filter((entry) => entry.isIntersecting).forEach((entry) => {
      near.unobserve(entry.target);
      const note = notes.find((item) => item.el === entry.target);
      if (note && !note.asked) load(note);
    });
  }, { rootMargin: '900px 0px' });

  // 列出来是最近问的在前；同一句问过几次的，先问的摆在上面。
  (list ? [...list.querySelectorAll('.asked li')].reverse() : []).forEach((item) => {
    const { id, kind, title, line, beside } = item.dataset;
    if (!kind) return;
    const range = find(line || beside);
    // 这一页上没有这一句（切到了原文，或者只看其中一节）：留着链接。
    if ((line || beside) && !range) return;
    const note = add({ kind, title, line, range, open: wide.matches });
    note.id = id;
    note.el.id = `a-${id}`;
    say(note, '正在加载', true);
    item.remove();
    near.observe(note.el);
  });
  const rest = list && list.querySelector('.asked');
  if (rest && !rest.children.length) rest.remove();
  arrange();

  function jump() {
    const note = notes.find((item) => item.el.id && `#${item.el.id}` === window.location.hash);
    if (!note) return;
    if (!note.asked) load(note);
    note.el.open = true;
    arrange();
    note.el.scrollIntoView({ block: 'start' });
  }
  jump();
  window.addEventListener('hashchange', jump);
})();
