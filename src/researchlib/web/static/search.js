// 搜索页的脚本：框和框下面两栏、原处展开、AI 读到哪一步、从文章回到这里时还在原来的地方。
// 没有它也能用：按箭头搜，每段直接摆全文（find.css 的 scripting: none）。
(function () {
  'use strict';
  var root = document.querySelector('.find');
  if (!root) return;

  // —— 框 ——

  var head = root.querySelector('.find-head');
  if (head) {
    var box = head.querySelector('textarea[name="q"]');
    var when = head.querySelector('select[name="when"]');
    var dates = head.querySelector('.dates');
    var asked = box.value.trim();
    // 回车就搜，换行用 Shift 加回车；输入法正在选字时的回车不算。
    box.addEventListener('keydown', function (event) {
      if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229) return;
      event.preventDefault();
      head.requestSubmit();
    });
    head.addEventListener('submit', function (event) {
      if (!box.value.trim()) { event.preventDefault(); box.focus(); return; }
      // 空着的几栏不写进地址；日期框只在自己选日期时算数。
      var picking = when && when.value === 'pick';
      head.querySelectorAll('select, .dates input').forEach(function (field) {
        field.disabled = !field.value || (field.type === 'date' && !picking);
      });
    });
    window.addEventListener('pageshow', function () {
      head.querySelectorAll(':disabled').forEach(function (field) { field.disabled = false; });
    });
    if (!(window.CSS && CSS.supports('field-sizing', 'content'))) {
      var grow = function () { box.style.height = 'auto'; box.style.height = box.scrollHeight + 'px'; };
      box.addEventListener('input', grow);
      grow();
    }
    // 搜过了再换作者、时间，按框里现在的字重新找；还没搜的等读者写好再说。
    head.addEventListener('change', function (event) {
      if (event.target === when && dates) {
        dates.hidden = when.value !== 'pick';
        if (when.value === 'pick') { dates.querySelector('input').focus(); return; }
      }
      if (event.target.matches('select') && asked) head.requestSubmit();
    });
  }

  // —— 展开一段：先看到的那几句停在原来的地方，前后的字往两头长 ——

  function anchor(item) {
    return item.querySelector('.words p:not(.rest)') || item;
  }
  function turn(item, open) {
    var button = item.querySelector('.more');
    item.classList.toggle('open', open);
    if (!button) return;
    button.setAttribute('aria-expanded', open ? 'true' : 'false');
    button.textContent = open ? '收起' : button.dataset.closed;
  }
  // 收起以后回到这一段开头，不落到下面几段去。
  function toggle(item) {
    var open = !item.classList.contains('open');
    var line = anchor(item);
    // 前面也有收着的字时，这一行在展开以后从中间开始：量第一个露着的字。
    var spot = document.createRange();
    var first = Array.prototype.find.call(line.childNodes, function (node) { return !(node.classList && node.classList.contains('rest')); }) || line;
    spot.selectNodeContents(first);
    var before = spot.getClientRects()[0] || line.getBoundingClientRect();
    turn(item, open);
    var after = spot.getClientRects()[0] || line.getBoundingClientRect();
    window.scrollBy({ top: after.top - before.top, behavior: 'instant' });
    if (!open && item.getBoundingClientRect().top < 0) item.scrollIntoView({ block: 'start', behavior: 'instant' });
  }
  root.addEventListener('click', function (event) {
    var button = event.target.closest('.more');
    if (button) toggle(button.closest('.said'));
  });

  // —— AI 整理的目录（折叠屏展开、横着的平板上在左边）：正读到哪一步，那一步加粗 ——

  var steps = Array.prototype.slice.call(root.querySelectorAll('.steps a'));
  function mark() {
    if (!steps[0].offsetParent) return;
    var line = window.innerHeight / 3;
    var end = window.innerHeight + window.scrollY > document.documentElement.scrollHeight - 2;
    var now = steps.filter(function (link) {
      return end || document.getElementById(link.hash.slice(1)).getBoundingClientRect().top < line;
    }).pop() || steps[0];
    steps.forEach(function (link) {
      if (link === now) link.setAttribute('aria-current', 'true'); else link.removeAttribute('aria-current');
    });
  }
  if (steps.length) {
    mark();
    ['scroll', 'resize'].forEach(function (name) { window.addEventListener(name, mark, { passive: true }); });
  }

  // —— 请 AI 读完：不离开这一页，按钮那里换成进度，隔几秒取一次；读者照样往下看原文 ——

  var EVERY = 4000;
  var SLOW = 20000;
  var CHOICE = 'research-ask-choice';
  var offer = root.querySelector('.offer');
  var made = document.getElementById('made');
  var misses = 0;
  var timer = 0;
  var busy = false;

  // 交出去到有回音要两三秒：按钮变灰，第二下不算。
  root.addEventListener('submit', function (event) {
    var form = event.target;
    // 还没搜时下面那几句现成的问法由 ask.js 管，两边都管就谁也交不出去。
    if (form.method !== 'post' || form.closest('.askp')) return;
    if (form.dataset.sent) { event.preventDefault(); return; }
    form.dataset.sent = '1';
    form.querySelectorAll('button[type="submit"]').forEach(function (button) { button.setAttribute('aria-busy', 'true'); });
    if (form === offer && window.fetch && window.URLSearchParams) { event.preventDefault(); ask(); }
  });
  function free(form) {
    delete form.dataset.sent;
    form.querySelectorAll('[aria-busy]').forEach(function (button) { button.removeAttribute('aria-busy'); });
  }
  window.addEventListener('pageshow', function () { root.querySelectorAll('form[data-sent]').forEach(free); });

  function ask() {
    var body = new URLSearchParams(new FormData(offer));
    fetch('/ask', { method: 'POST', body: body, headers: { 'X-Part': '1' } }).then(piece).then(function (got) {
      if (got.status === 'done') { location.assign('/ask/' + got.node.dataset.id); return; }
      if (made) made.remove();
      made = got.node;
      offer.before(made);
      // 没交成的（今天的次数满了），话写在按钮上面，按钮留着。
      if (got.status === 'none') { free(offer); return; }
      offer.remove();
      made.focus({ preventScroll: true });
      watch(EVERY);
    }).catch(function () {
      // 没有回音不等于没交上：照老办法再交一次，编号一样，已经交上的不会读两遍。
      offer.submit();
    });
  }
  function piece(response) {
    var status = response.headers.get('X-Answer-Status');
    if (!response.ok || !status) throw new Error(String(response.status));
    return response.text().then(function (html) {
      var box = document.createElement('template');
      box.innerHTML = html;
      return { status: status, node: box.content.querySelector('.made') };
    });
  }

  function watch(wait) {
    window.clearTimeout(timer);
    timer = window.setTimeout(poll, document.hidden ? SLOW : wait);
  }
  function poll() {
    if (busy) return;
    busy = true;
    fetch('/ask/' + made.dataset.id + '/part', { cache: 'no-store' }).then(piece).then(function (got) {
      misses = 0;
      if (got.status === 'running') { step(got.node); watch(EVERY); } else finish(got);
    }).catch(function () {
      misses += 1;
      watch(Math.min(SLOW, EVERY * (misses + 1)));
    }).then(function () { busy = false; });
  }
  // 还在读：只改字和进度条，不整块换掉。
  function step(next) {
    ['.now', '.aside'].forEach(function (name) {
      var was = made.querySelector(name), will = next.querySelector(name);
      if (was && will && was.innerHTML !== will.innerHTML) was.innerHTML = will.innerHTML;
    });
    made.querySelector('.bar').style.cssText = next.querySelector('.bar').style.cssText;
  }
  // 读完了。还看着进度的，直接换成挑好的那一页；已经往下看原文的不打断，在下面提一声。
  function finish(got) {
    var box = made.getBoundingClientRect();
    var watching = box.bottom > 0 && box.top < window.innerHeight;
    var there = '/ask/' + made.dataset.id;
    var ready = got.node.querySelector('.picked');
    if (ready && watching) {
      if (location.pathname === there) location.reload(); else location.assign(there);
      return;
    }
    // 进度在上面、已经看不见了：换掉以后高矮不一样，正读着的那一段留在原处。
    var reading = Array.prototype.find.call(root.querySelectorAll('.said'), function (item) { return item.getBoundingClientRect().bottom > 0; });
    var before = reading && reading.getBoundingClientRect().top;
    made.replaceWith(got.node);
    made = got.node;
    if (reading && !watching) window.scrollBy({ top: reading.getBoundingClientRect().top - before, behavior: 'instant' });
    if (!ready) return;
    document.title = '整理好了：' + (asked || document.title);
    var link = document.createElement('a');
    link.className = 'ready';
    link.href = there;
    link.append('AI 整理好了，去看');
    link.append(ready.querySelector('svg').cloneNode(true));
    root.append(link);
  }
  if (made && made.dataset.status === 'running') watch(EVERY);
  document.addEventListener('visibilitychange', function () {
    if (document.hidden || !made || !made.querySelector('.now')) return;
    window.clearTimeout(timer);
    poll();
  });

  if (offer) {
    // 读多少、用哪个模型，记住上次选的；和默认不一样时露着，免得忘了改过。
    offer.querySelectorAll('select').forEach(function (select) {
      var saved = (local(CHOICE) || {})[select.name];
      if (saved && Array.prototype.some.call(select.options, function (option) { return option.value === saved; })) {
        select.value = saved;
        select.closest('details').open = true;
      }
      select.addEventListener('change', function () {
        var all = local(CHOICE) || {};
        all[select.name] = select.value;
        try { localStorage.setItem(CHOICE, JSON.stringify(all)); } catch (e) { /* 记不住就算了 */ }
        howLong();
      });
    });
    howLong();
  }
  // 手机上选项收着的时候，按钮右边写着要读多久：照选中的那一项写（「只读最相关的，一两分钟」）。
  function howLong() {
    var told = offer.querySelector('.how .tight');
    var depth = offer.querySelector('select[name="depth"]');
    if (told && depth) told.textContent = depth.options[depth.selectedIndex].text.split('，').pop();
  }
  function local(key) {
    try { return JSON.parse(localStorage.getItem(key) || 'null'); } catch (e) { return null; }
  }

  // —— 从结果点进文章以后回得来（Zhilin 11-16：点进去就回不到全部结果）——
  // 记下这页滚到哪、哪几段展开着（sessionStorage，只在这个标签页里）；点文章的「返回搜索结果」或浏览器后退
  // 回到这里时还原。存不了（隐私模式、禁用存储）就什么都不做，浏览器后退照旧能用。

  var RETURNING = 'research-search-returning';
  var here = location.pathname + location.search;
  var stateKey = 'research-search-state:' + here;
  var MAX_AGE = 12 * 3600 * 1000;

  function save(key, value) {
    try { sessionStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* 存不了就算了 */ }
  }
  function read(key) {
    try { return JSON.parse(sessionStorage.getItem(key) || 'null'); } catch (e) { return null; }
  }
  function drop(key) {
    try { sessionStorage.removeItem(key); } catch (e) { /* 同上 */ }
  }
  function passages() {
    return Array.prototype.slice.call(root.querySelectorAll('.said'));
  }
  function address(item) {
    return item.querySelector('.from a').getAttribute('href');
  }
  function snapshot() {
    var open = passages().filter(function (item) { return item.classList.contains('open'); }).map(address);
    save(stateKey, { y: window.scrollY, open: open, at: Date.now() });
  }
  document.addEventListener('click', function (event) {
    var link = event.target.closest ? event.target.closest('a[href^="/articles/"]') : null;
    if (link) snapshot();
  });
  window.addEventListener('pagehide', snapshot);
  window.addEventListener('pageshow', function (event) {
    // 浏览器整页缓存着的（后退时原样拿回来）不用动。
    if (event.persisted) return;
    var entry = performance.getEntriesByType ? performance.getEntriesByType('navigation')[0] : null;
    var back = entry && entry.type === 'back_forward';
    var returning = read(RETURNING) === here;
    drop(RETURNING);
    if (!back && !returning) return;
    var saved = read(stateKey);
    if (!saved || Date.now() - saved.at > MAX_AGE) return;
    // 新资料可能改变排序，按那一段的地址恢复，不能拿旧位置去展开另一段。
    var open = new Set(saved.open || []);
    passages().forEach(function (item) { if (open.has(address(item))) turn(item, true); });
    if (saved.y) window.scrollTo(0, saved.y);
  });
}());
