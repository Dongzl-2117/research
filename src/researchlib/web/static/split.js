// 搜索和问 AI 两页共用的脚本：下拉框和填空的候选换成一样的菜单、换一种问法、从右边拉出「问过的」。
// 没有它也能用：下拉框是浏览器自己的，换问法是换一个地址，「问过的」连到整页。
(() => {
  'use strict';
  const page = document.querySelector('.panes');
  if (!page) return;
  const make = (tag, props = {}, ...kids) => { const node = Object.assign(document.createElement(tag), props); node.append(...kids); return node; };

  // —— 菜单 ——

  let menu = null;
  let owner = null;
  const shut = () => {
    if (!menu) return;
    menu.remove();
    owner.setAttribute('aria-expanded', 'false');
    owner.removeAttribute('aria-activedescendant');
    menu = owner = null;
  };
  const rows = () => [...menu.querySelectorAll('[role="option"]')];
  const point = (row) => {
    rows().forEach((one) => one.classList.toggle('at', one === row));
    if (!row) { owner.removeAttribute('aria-activedescendant'); return; }
    owner.setAttribute('aria-activedescendant', row.id);
    row.scrollIntoView({ block: 'nearest' });
  };
  // items：{ value, text, note, group }；now 是现在选着的；pick(item) 选中以后做什么。
  const open = (from, items, now, pick) => {
    shut();
    if (!items.length) return;
    owner = from;
    menu = make('div', { className: 'menu', id: 'menu' });
    menu.setAttribute('role', 'listbox');
    let group = '';
    items.forEach((item, at) => {
      if ((item.group || '') !== group) { group = item.group || ''; if (group) menu.append(make('b', { textContent: group })); }
      const row = make('div', { id: `menu-${at}` }, make('span', { textContent: item.text }));
      if (item.note) row.append(make('small', { textContent: item.note }));
      row.setAttribute('role', 'option');
      row.setAttribute('aria-selected', String(item.value === now));
      row.addEventListener('click', () => { const back = owner; shut(); pick(item); if (back.isConnected && !back.hidden) back.focus({ preventScroll: true }); });
      menu.append(row);
    });
    // 点菜单时焦点留在原来的地方。
    menu.addEventListener('mousedown', (event) => event.preventDefault());
    document.body.append(menu);
    const spot = from.getBoundingClientRect();
    const below = window.innerHeight - spot.bottom;
    const up = below < menu.offsetHeight + 12 && spot.top > below;
    menu.style.left = `${Math.max(8, Math.min(spot.left, document.documentElement.clientWidth - menu.offsetWidth - 8)) + window.scrollX}px`;
    menu.style.top = `${(up ? spot.top - menu.offsetHeight - 6 : spot.bottom + 6) + window.scrollY}px`;
    from.setAttribute('aria-expanded', 'true');
    from.setAttribute('aria-controls', 'menu');
    const chosen = menu.querySelector('[aria-selected="true"]');
    if (chosen) menu.scrollTop = Math.max(0, chosen.offsetTop - 80);
  };
  // 上下键、回车、Esc。返回 true 是这一下已经用掉了。
  const steer = (event) => {
    if (!menu || event.isComposing) return false;
    if (event.key === 'Escape') { shut(); return true; }
    if (event.key === 'Tab') { shut(); return false; }
    const all = rows();
    const at = all.findIndex((row) => row.classList.contains('at'));
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      const from = at < 0 ? all.findIndex((row) => row.getAttribute('aria-selected') === 'true') : at;
      const step = event.key === 'ArrowDown' ? 1 : -1;
      point(all[from < 0 ? (step > 0 ? 0 : all.length - 1) : (from + step + all.length) % all.length]);
      return true;
    }
    if (event.key === 'Enter' && at >= 0) { all[at].click(); return true; }
    return false;
  };
  document.addEventListener('click', (event) => {
    if (menu && !menu.contains(event.target) && !owner.contains(event.target)) shut();
  });
  window.addEventListener('resize', shut);

  const counted = /^(.*)（(\d+ 篇)）$/;
  const read = (option) => {
    const [, text, note] = counted.exec(option.text) || [null, option.text, ''];
    const group = option.parentElement.tagName === 'OPTGROUP' ? option.parentElement.label : '';
    return { value: option.value, text, note, group };
  };
  const synced = [];
  page.querySelectorAll('.split-main select').forEach((select) => {
    const label = make('span');
    const button = make('button', { type: 'button', className: `pick ${select.className}` }, label);
    button.insertAdjacentHTML('beforeend', '<svg viewBox="0 0 12 12" aria-hidden="true"><path d="m2.750 4.500 3.250 3.250L9.250 4.500"/></svg>');
    button.setAttribute('role', 'combobox');
    button.setAttribute('aria-haspopup', 'listbox');
    button.setAttribute('aria-expanded', 'false');
    const sync = () => {
      const option = select.options[select.selectedIndex];
      label.textContent = option ? read(option).text : '';
      button.setAttribute('aria-label', `${select.getAttribute('aria-label')}：${label.textContent}`);
      button.hidden = select.hidden;
    };
    const show = () => open(button, [...select.options].map(read), select.value, (item) => {
      if (select.value === item.value && item.value !== 'pick') return;
      select.value = item.value;
      sync();
      select.dispatchEvent(new Event('change', { bubbles: true }));
    });
    button.addEventListener('click', () => { if (owner === button) shut(); else show(); });
    button.addEventListener('keydown', (event) => {
      if (steer(event)) { event.preventDefault(); return; }
      if (!menu && (event.key === 'ArrowDown' || event.key === 'ArrowUp')) { event.preventDefault(); show(); }
    });
    select.addEventListener('change', sync);
    select.classList.add('picked-by');
    select.after(button);
    sync();
    synced.push(sync);
  });
  window.addEventListener('pageshow', () => synced.forEach((sync) => sync()));

  // 填空：点进去列出候选，打字就按字筛；也可以写候选里没有的。空着离开，放回原来的字。
  page.querySelectorAll('input.slot[list]').forEach((input) => {
    const names = [...document.getElementById(input.getAttribute('list')).options].map((option) => option.value);
    input.removeAttribute('list');
    input.setAttribute('role', 'combobox');
    input.setAttribute('aria-expanded', 'false');
    input.setAttribute('aria-autocomplete', 'list');
    let before = input.value;
    const fit = () => { input.size = Math.max(4, [...(input.value || input.placeholder)].reduce((sum, char) => sum + (char > '\u2e7f' ? 2 : 1), 0)); };
    const show = (typed) => {
      const told = typed.trim().toLowerCase();
      const found = names.filter((name) => name.toLowerCase().includes(told));
      if (told) found.sort((a, b) => b.toLowerCase().startsWith(told) - a.toLowerCase().startsWith(told));
      open(input, found.slice(0, 40).map((name) => ({ value: name, text: name })), input.value, (item) => { input.value = before = item.value; fit(); });
    };
    input.addEventListener('focus', () => { before = input.value || before; input.select(); });
    input.addEventListener('click', () => { if (owner !== input) { input.select(); show(''); } });
    input.addEventListener('input', () => { fit(); show(input.value); });
    input.addEventListener('blur', () => { if (owner === input) shut(); if (!input.value.trim()) { input.value = before; fit(); } });
    input.addEventListener('keydown', (event) => {
      if (steer(event)) { event.preventDefault(); return; }
      if (!menu && event.key === 'ArrowDown') { event.preventDefault(); show(''); }
      // 清空着按回车，按原来的字交。
      if (event.key === 'Enter' && !event.isComposing && !input.value.trim()) { input.value = before; fit(); }
    });
    fit();
  });

  // —— 问的那个框 ——

  const typing = (area) => {
    // 回车就交，换行用 Shift 加回车；输入法正在选字时的回车不算。
    area.addEventListener('keydown', (event) => {
      if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229) return;
      event.preventDefault();
      area.form.requestSubmit();
    });
    if (window.CSS && CSS.supports('field-sizing', 'content')) return;
    const grow = () => { area.style.height = 'auto'; area.style.height = `${area.scrollHeight}px`; };
    area.addEventListener('input', grow);
    if (area.value) grow();
  };
  page.querySelectorAll('.ask-box textarea').forEach(typing);

  const kinds = [...page.querySelectorAll('.ask-kinds a')];
  const turn = (kind) => {
    shut();
    page.querySelectorAll('.say > fieldset').forEach((set) => { set.hidden = set.disabled = set.dataset.form !== kind; });
    page.querySelectorAll('select[data-not]').forEach((select) => { select.hidden = select.disabled = select.dataset.not === kind; });
    synced.forEach((sync) => sync());
    kinds.forEach((link) => { if (link.dataset.kind === kind) link.setAttribute('aria-current', 'true'); else link.removeAttribute('aria-current'); });
  };
  // 再点一下选中的那种，回到自己写。
  kinds.forEach((link) => link.addEventListener('click', (event) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey) return;
    event.preventDefault();
    const on = link.hasAttribute('aria-current');
    turn(on ? '' : link.dataset.kind);
    const area = page.querySelector('.say > fieldset:not([hidden]) textarea');
    if (area) area.focus();
  }));

  // 读多少、用哪个模型，记住上次选的。
  const CHOICE = 'research-ask-choice';
  const saved = () => { try { return JSON.parse(localStorage.getItem(CHOICE) || 'null') || {}; } catch { return {}; } };
  page.querySelectorAll('.ask-foot select:is([name="depth"], [name="llm"])').forEach((select) => {
    const last = saved()[select.name];
    if ([...select.options].some((option) => option.value === last)) select.value = last;
    select.addEventListener('change', () => {
      try { localStorage.setItem(CHOICE, JSON.stringify({ ...saved(), [select.name]: select.value })); } catch { /* 记不住就算了 */ }
    });
  });
  synced.forEach((sync) => sync());

  // 交出去到跳转要一两秒：按钮变灰，第二下不算。以前那种回答里的表单由 ask.js 管，两边都管就谁也交不出去。
  page.addEventListener('submit', (event) => {
    const form = event.target;
    if (form.method !== 'post' || form.closest('.askp')) return;
    const own = form.querySelector('textarea[name="q"]');
    if (own && !own.matches(':disabled') && !own.value.trim()) { event.preventDefault(); own.focus(); return; }
    if (form.dataset.sent) { event.preventDefault(); return; }
    form.dataset.sent = '1';
    form.querySelectorAll('button[type="submit"]').forEach((button) => button.setAttribute('aria-busy', 'true'));
  });
  window.addEventListener('pageshow', () => page.querySelectorAll('form[data-sent]').forEach((form) => {
    delete form.dataset.sent;
    form.querySelectorAll('[aria-busy]').forEach((button) => button.removeAttribute('aria-busy'));
  }));

  // —— 窄屏上的「问过的」 ——

  const side = document.getElementById('past');
  const opener = page.querySelector('.open-past');
  if (side && opener) {
    const shade = make('button', { type: 'button', className: 'split-shade' });
    shade.setAttribute('aria-label', '关闭');
    const close = () => {
      if (!side.classList.contains('show')) return;
      side.classList.remove('show');
      shade.remove();
      document.documentElement.style.overflow = '';
      opener.focus({ preventScroll: true });
    };
    opener.addEventListener('click', (event) => {
      if (event.metaKey || event.ctrlKey || event.shiftKey) return;
      event.preventDefault();
      side.classList.add('show');
      side.after(shade);
      document.documentElement.style.overflow = 'hidden';
      side.focus({ preventScroll: true });
    });
    shade.addEventListener('click', close);
    document.addEventListener('keydown', (event) => { if (event.key === 'Escape') close(); });
    window.addEventListener('pagehide', close);
    window.addEventListener('resize', () => { if (!opener.offsetParent) close(); });
  }
})();
