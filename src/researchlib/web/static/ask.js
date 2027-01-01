// 以前写成文章的回答（answer.html）的脚本。没有它也能用：表单照常提交。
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
