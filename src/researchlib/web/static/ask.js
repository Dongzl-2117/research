// 问库几页的脚本（ask.html、answer.html）。没有它也能用：表单照常提交，等回答的页面每 8 秒自己刷新。
(() => {
  'use strict';
  const root = document.querySelector('.askp');
  if (!root) return;

  const sheet = document.getElementById('answer');
  const beside = window.matchMedia('(min-width: 1160px)');

  // 目录伸到正文旁边时，第一处原话要让开它（原话挨个往下排，挪第一处就够）。
  function settle() {
    if (!sheet) return;
    const edge = sheet.querySelector('.head.open .toc');
    const notes = [...sheet.querySelectorAll('.note:not(.fold)')];
    notes.slice(0, 1).forEach((note) => note.style.removeProperty('margin-top'));
    if (!edge || !notes.length || !beside.matches) return;
    const over = edge.getBoundingClientRect().bottom + 28 - notes[0].getBoundingClientRect().top;
    if (over > 0) notes[0].style.marginTop = `${Math.ceil(over + 5)}px`;
  }
  settle();
  beside.addEventListener('change', settle);
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(settle);

  // —— 等回答：隔几秒取一次中间那一块换上去 ——

  const READING = 4000;
  const WRITING = 2500;
  const SLOW = 20000;
  let misses = 0;
  let last = '';
  let timer = 0;

  // 换之前记下窗口最上面那一节停在哪里、哪几处原话开着，换完摆回去：正读着的地方不跳。
  function place() {
    const spots = [...sheet.querySelectorAll('section[id], h1')];
    const spot = spots.filter((node) => node.getBoundingClientRect().top <= 80).pop();
    return spot && spot.id ? { id: spot.id, top: spot.getBoundingClientRect().top } : null;
  }

  function swap(html) {
    const at = place();
    const open = [...sheet.querySelectorAll('.t:checked')].map((box) => box.id);
    const focused = document.activeElement && sheet.contains(document.activeElement) ? document.activeElement.id : '';
    sheet.innerHTML = html;
    open.forEach((id) => { const box = document.getElementById(id); if (box) box.checked = true; });
    if (focused && document.getElementById(focused)) document.getElementById(focused).focus({ preventScroll: true });
    settle();
    const now = at && document.getElementById(at.id);
    if (now) window.scrollBy({ top: now.getBoundingClientRect().top - at.top, behavior: 'instant' });
  }

  function selecting() {
    const range = window.getSelection();
    return !!range && !range.isCollapsed && sheet.contains(range.anchorNode);
  }

  async function poll() {
    let wait = READING;
    try {
      const response = await fetch(`/ask/${sheet.dataset.id}/part`, { headers: { Accept: 'text/html' }, cache: 'no-store' });
      if (!response.ok) throw new Error(String(response.status));
      const status = response.headers.get('X-Answer-Status');
      const html = await response.text();
      misses = 0;
      if (html !== last && !selecting()) {
        swap(html);
        last = html;
        sheet.dataset.status = status;
      }
      if (status !== 'running' && last === html) {
        document.title = document.title.replace(/^正在写：/, status === 'done' ? '写好了：' : '没写完：');
        return;
      }
      if (response.headers.get('X-Answer-Stage') === 'writing') wait = WRITING;
    } catch (error) {
      misses += 1;
      wait = Math.min(SLOW, READING * misses);
    }
    timer = window.setTimeout(poll, document.hidden ? SLOW : wait);
  }

  if (sheet && sheet.dataset.status === 'running') {
    timer = window.setTimeout(poll, WRITING);
    document.addEventListener('visibilitychange', () => {
      if (document.hidden || sheet.dataset.status !== 'running') return;
      window.clearTimeout(timer);
      poll();
    });
  }

  // —— 出处：一次只开一处，点别处或按 Esc 收起 ——

  if (sheet) {
    const shut = (except) => sheet.querySelectorAll('.t:checked').forEach((box) => { if (box !== except) box.checked = false; });
    sheet.addEventListener('change', (event) => {
      if (event.target.matches('.t') && event.target.checked && beside.matches) shut(event.target);
    });
    document.addEventListener('click', (event) => {
      if (beside.matches && !event.target.closest('.q, .t, .note')) shut();
    });
    document.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape' || event.isComposing) return;
      const inside = document.activeElement && document.activeElement.closest('.askp .note');
      if (inside) inside.previousElementSibling.focus();
      shut();
    });
    // 以前的链接 /ask/12#c-34 指的是第 34 段原文，现在在另一页；#answer-checks 是收着的一块，点过来就打开。
    const hash = window.location.hash;
    if (/^#c-\d+$/.test(hash)) window.location.replace(`/ask/${sheet.dataset.id}/passages${hash}`);
    const box = hash.length > 1 && document.getElementById(hash.slice(1));
    if (box && box.tagName === 'DETAILS') { box.open = true; box.scrollIntoView(); }
  }

  // —— 首页 ——

  const key = 'research-ask-choice';
  const choices = [...root.querySelectorAll('.box select[name="depth"], .box select[name="llm"]')];
  const read = () => { try { return JSON.parse(localStorage.getItem(key)) || {}; } catch (error) { return {}; } };
  const saved = read();
  choices.forEach((select) => {
    // 读多少、用哪个模型，记住上次选的。
    if ([...select.options].some((option) => option.value === saved[select.name])) select.value = saved[select.name];
    select.addEventListener('change', () => {
      try { localStorage.setItem(key, JSON.stringify({ ...read(), [select.name]: select.value })); } catch (error) { /* 记不住就算了 */ }
    });
  });

  // 填空：点进去先清空，候选才列得全；没改就离开，放回原来的字。本来空着的，提示照旧。
  root.querySelectorAll('.asks input[list]').forEach((input) => {
    let before = input.value;
    const hint = input.placeholder;
    const fit = () => { input.size = Math.max(4, [...(input.value || input.placeholder)].reduce((sum, char) => sum + (char > '\u2e7f' ? 2 : 1), 0)); };
    input.addEventListener('focus', () => { before = input.value; input.placeholder = before || hint; input.value = ''; fit(); });
    input.addEventListener('input', fit);
    input.addEventListener('blur', () => { if (!input.value.trim()) input.value = before; input.placeholder = hint; fit(); });
    input.form.addEventListener('submit', () => { if (!input.value.trim()) input.value = before; });
    input.addEventListener('keydown', (event) => {
      // 清空着按回车也按原来的字交。
      if (event.key === 'Enter' && !event.isComposing && !input.value.trim()) input.value = before;
    });
  });

  root.querySelectorAll('.box textarea, .asks textarea').forEach((area) => {
    // 回车就交，换行用 Shift 加回车；输入法正在选字时的回车不算。
    area.addEventListener('keydown', (event) => {
      if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229) return;
      event.preventDefault();
      area.form.requestSubmit();
    });
    if (window.CSS && CSS.supports('field-sizing', 'content')) return;
    const grow = () => { area.style.height = 'auto'; area.style.height = `${Math.min(area.scrollHeight + 2, 320)}px`; };
    area.addEventListener('input', grow);
    if (area.value) grow();
  });

  // 交出去到跳转要一两秒：按钮变灰，第二下不算。
  root.addEventListener('submit', (event) => {
    const form = event.target;
    if (form.dataset.sent) { event.preventDefault(); return; }
    form.dataset.sent = '1';
    form.querySelectorAll('button[type="submit"]').forEach((button) => button.setAttribute('aria-busy', 'true'));
  });
  window.addEventListener('pageshow', () => {
    root.querySelectorAll('form[data-sent]').forEach((form) => {
      delete form.dataset.sent;
      form.querySelectorAll('[aria-busy]').forEach((button) => button.removeAttribute('aria-busy'));
    });
  });
})();
