// 只读 DOM：长文用已有章节建目录；表格可用键盘横向滚动。
(() => {
  const reader = document.querySelector('.reader');
  if (!reader) return;
  const body = reader.querySelector('.bilingual, .prose');
  if (!body) return;
  if (body.classList.contains('filing')) return readFiling(reader, body);
  body.querySelectorAll('table').forEach(table => {
    table.tabIndex = 0;
    if (!table.getAttribute('aria-label') && !table.querySelector('caption')) {
      table.setAttribute('aria-label', '数据表，可横向滚动');
    }
  });
  if ((body.textContent || '').length < 12000) return;
  const headings = [...body.querySelectorAll('h2, h3, h4, h5, h6')]
    .filter(heading => !heading.closest('.bilingual-zh') && heading.textContent.trim());
  if (headings.length < 3) return;
  const toc = document.createElement('details');
  toc.className = 'article-toc';
  const summary = document.createElement('summary');
  summary.textContent = `文章目录（${headings.length}节）`;
  toc.append(summary);
  const list = document.createElement('ol');
  headings.forEach((heading, index) => {
    if (!heading.id) {
      let id = `article-section-${index + 1}`;
      while (document.getElementById(id)) id += '-section';
      heading.id = id;
    }
    const item = document.createElement('li');
    const link = document.createElement('a');
    link.href = `#${encodeURIComponent(heading.id)}`;
    link.textContent = heading.textContent.trim();
    item.append(link);
    list.append(item);
  });
  toc.append(list);
  body.before(toc);

  // 财报：目录服务端排好了，这里管点了就收起、打开时停在读到的那一节；表比屏幕宽的，右边淡出去表示还能往右滑。
  function readFiling(reader, body) {
    const more = box => box.classList.toggle('has-more', box.scrollWidth - box.clientWidth - box.scrollLeft > 4);
    const watch = new ResizeObserver(entries => entries.forEach(entry => more(entry.target)));
    const slide = root => root.querySelectorAll('.ft-scroll').forEach(box => {
      box.tabIndex = 0;
      box.setAttribute('role', 'group');
      box.setAttribute('aria-label', '数据表，可横向滚动');
      box.addEventListener('scroll', () => more(box), {passive: true});
      watch.observe(box);
    });
    slide(body);
    readFolds(reader, body, slide);
    const toc = reader.querySelector('.filing-toc');
    if (!toc || !toc.showPopover) return;
    const links = [...toc.querySelectorAll('a')];
    toc.addEventListener('click', event => { if (event.target.closest('a')) toc.hidePopover(); });
    toc.addEventListener('toggle', event => {
      if (event.newState !== 'open') return;
      const read = links.filter(link => {
        const heading = document.getElementById(link.hash.slice(1));
        return heading && heading.getBoundingClientRect().top < 90;
      }).pop();
      links.forEach(link => link === read ? link.setAttribute('aria-current', 'true') : link.removeAttribute('aria-current'));
      if (read) read.scrollIntoView({block: 'center'});
    });
  }

  // 折起来的章节：打开时去取，取回来放在原位。从目录、从带着 #f3-s0 的地址过来的，打开以后停到那一节。
  function readFolds(reader, body, ready) {
    const taken = new Map();
    const take = fold => {
      if (!taken.has(fold)) taken.set(fold, fetch(fold.dataset.from).then(answer => {
        if (!answer.ok) throw new Error(answer.status);
        return answer.text();
      }).then(page => {
        const inside = new DOMParser().parseFromString(page, 'text/html').querySelector('.prose.filing');
        fold.replaceChildren(fold.firstElementChild, ...inside.childNodes);
        ready(fold);
      }).catch(() => taken.delete(fold)));  // 没取到：里面那条链接还在，再点一次再取
      return taken.get(fold);
    };
    const show = target => {
      const fold = document.getElementById(target.replace(/-s\d+$/, ''));
      if (!fold || !fold.matches('.fold')) return;
      fold.open = true;
      take(fold).then(() => (document.getElementById(target) || fold).scrollIntoView());
    };
    body.querySelectorAll('.fold').forEach(fold => fold.addEventListener('toggle', () => {
      if (fold.open) take(fold);
      else if (fold.getBoundingClientRect().top < 0) fold.scrollIntoView();  // 读到中间收起来，停在它原来的那一行
    }));
    reader.addEventListener('click', event => {
      const link = event.target.closest('a[data-fold]');
      if (!link || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      history.replaceState(history.state, '', link.hash);
      show(link.hash.slice(1));
    });
    const here = () => /^#f\d+(-s\d+)?$/.test(location.hash) && show(location.hash.slice(1));
    here();
    window.addEventListener('hashchange', here);
  }
})();

// 重复整对只是折叠，引用仍应打开对应的出现位置。
(function () {
  function openBilingualReference() {
    var targetId = '';
    try { targetId = decodeURIComponent(location.hash.slice(1)); } catch (_) { return; }
    var item = targetId ? document.getElementById(targetId) : null;
    item = item || document.querySelector('.is-quoted');
    var opened = false;
    for (var node = item; node; node = node.parentElement) {
      if (node.tagName === 'DETAILS' && !node.open) { node.open = true; opened = true; }
    }
    if (opened && item) item.scrollIntoView({block: 'center'});
  }
  openBilingualReference();
  window.addEventListener('hashchange', openBilingualReference);
}());

// 回链属于这一次阅读。由搜索页进来时取它的实际地址，翻节或切换语言时再传给同一篇的下一页。
(function () {
  const readerPath = /^\/articles\/(\d+)(?:\/(?:zh|original))?$/;
  // AI 读完挑出来的几段和搜索结果是同一种页面，点进文章也要回得去。
  const answer = /^\/ask\/\d+(?:$|\?)/;
  const article = location.pathname.match(readerPath);
  const top = document.querySelector('.reader-top');
  if (!article || !top) return;

  const previous = document.referrer ? new URL(document.referrer) : null;
  const key = 'research-search-reader';
  const here = location.pathname + location.search;
  let recent;
  try { recent = JSON.parse(sessionStorage.getItem(key)); } catch (_) { /* 浏览器允许不存储 */ }
  let url = history.state && history.state.researchSearchUrl;
  if (!url && previous && previous.origin === location.origin) {
    const from = previous.pathname + previous.search;
    if ((previous.pathname === '/search' && previous.search) || answer.test(previous.pathname)) url = from;
    else if (recent && recent.from === from && previous.pathname.match(readerPath)?.[1] === article[1]) url = recent.url;
  }
  const navigation = performance.getEntriesByType?.('navigation')[0];
  if (!url && navigation?.type === 'reload' && recent && recent.from === here) url = recent.url;

  if (typeof url !== 'string' || !(url.startsWith('/search?') || answer.test(url))) url = null;
  function markActiveReader() {
    try {
      if (url) sessionStorage.setItem(key, JSON.stringify({from: here, url}));
      else sessionStorage.removeItem(key);
    } catch (_) { /* 仍可从当前浏览历史项或搜索页恢复 */ }
  }
  // 从作者或公司页打开同一篇，也要清掉前一轮阅读的来路；原页面从浏览器缓存恢复时则重新标记。
  markActiveReader();
  window.addEventListener('pageshow', markActiveReader);
  if (!url) return;
  function remember() {
    try { history.replaceState({...history.state, researchSearchUrl: url}, ''); } catch (_) { /* 回链仍可用 */ }
  }
  remember();
  window.addEventListener('hashchange', remember);

  var link = document.createElement('a');
  link.className = 'back back-search';
  link.href = url;
  var ns = 'http://www.w3.org/2000/svg';
  var icon = document.createElementNS(ns, 'svg');
  icon.setAttribute('viewBox', '0 0 24 24');
  icon.setAttribute('aria-hidden', 'true');
  var path = document.createElementNS(ns, 'path');
  path.setAttribute('d', 'M14.5 6.5 8.5 12l6 5.5');
  path.setAttribute('fill', 'none');
  path.setAttribute('stroke', 'currentColor');
  path.setAttribute('stroke-width', '1.8');
  path.setAttribute('stroke-linecap', 'round');
  path.setAttribute('stroke-linejoin', 'round');
  icon.append(path);
  link.append(icon, document.createTextNode('返回搜索结果'));
  const query = url.startsWith('/search?') && new URLSearchParams(url.slice(url.indexOf('?') + 1)).get('q');
  if (query) link.title = '回到「' + query + '」的结果';
  link.addEventListener('click', function () {
    try { sessionStorage.setItem('research-search-returning', JSON.stringify(url)); } catch (_) { /* 照常跳转 */ }
  });
  top.prepend(link);
}());
