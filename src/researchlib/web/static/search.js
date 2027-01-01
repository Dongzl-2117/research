// 搜索页和 AI 挑好的那一页的脚本：框、原处展开、AI 读到哪一步、最近搜过的、从文章回到这里时还在原来的地方。
// 没有它也能用：按放大镜搜，每段直接摆全文（find.css 的 scripting: none）。菜单和左栏在 split.js。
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
    // 左栏的每一项是链接（没有脚本时点得动）。有脚本就改框下面那两栏，框里刚打的字一起带上。
    (root.closest('.panes') || root).addEventListener('click', function (event) {
      var row = event.target.closest('.split-side a[data-field]');
      if (!row || event.metaKey || event.ctrlKey || event.shiftKey) return;
      var field = head.querySelector('select[name="' + row.dataset.field + '"]');
      event.preventDefault();
      field.value = row.dataset.value;
      row.closest('.split-side').querySelectorAll('a[data-field="' + row.dataset.field + '"]').forEach(function (other) {
        if (other === row) other.setAttribute('aria-current', 'true'); else other.removeAttribute('aria-current');
      });
      field.dispatchEvent(new Event('change', { bubbles: true }));
    });
    var clear = head.querySelector('.clear');
    if (clear) clear.addEventListener('click', function () {
      box.value = '';
      box.dispatchEvent(new Event('input', { bubbles: true }));
      box.focus();
    });
    if (clear) box.addEventListener('input', function () { clear.hidden = !box.value; });

    // 最近搜过的，只记在这台设备上。
    var RECENT = 'research-searches';
    var searches = (local(RECENT) || []).filter(function (one) { return typeof one === 'string'; });
    if (asked) {
      searches = [asked].concat(searches.filter(function (one) { return one !== asked; })).slice(0, 8);
      keep(RECENT, searches);
    }
    var recent = document.getElementById('recent');
    if (recent && searches.length) {
      searches.forEach(function (one) {
        var row = document.createElement('li'), link = document.createElement('a');
        link.href = '/search?q=' + encodeURIComponent(one);
        link.textContent = one.length > 60 ? one.slice(0, 60) + '…' : one;
        row.append(link);
        recent.querySelector('ul').append(row);
      });
      recent.hidden = false;
    }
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

  // —— AI 正在读：隔几秒取一次进度；读者照样往下看原文 ——

  var EVERY = 4000;
  var SLOW = 20000;
  var made = document.getElementById('made');
  var misses = 0;
  var timer = 0;
  var busy = false;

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
    if (ready && watching) { location.reload(); return; }
    // 进度在上面、已经看不见了：换掉以后高矮不一样，正读着的那一段留在原处。
    var reading = Array.prototype.find.call(root.querySelectorAll('.said'), function (item) { return item.getBoundingClientRect().bottom > 0; });
    var before = reading && reading.getBoundingClientRect().top;
    made.replaceWith(got.node);
    made = got.node;
    if (reading && !watching) window.scrollBy({ top: reading.getBoundingClientRect().top - before, behavior: 'instant' });
    if (!ready) return;
    document.title = '已完成：' + document.title;
    var link = document.createElement('a');
    link.className = 'ready';
    link.href = there;
    link.append('AI 整理已完成，查看');
    link.append(ready.querySelector('svg').cloneNode(true));
    root.append(link);
  }
  if (made && made.dataset.status === 'running') watch(EVERY);
  document.addEventListener('visibilitychange', function () {
    if (document.hidden || !made || !made.querySelector('.now')) return;
    window.clearTimeout(timer);
    poll();
  });

  function local(key) {
    try { return JSON.parse(localStorage.getItem(key) || 'null'); } catch (e) { return null; }
  }
  function keep(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* 记不住就算了 */ }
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
