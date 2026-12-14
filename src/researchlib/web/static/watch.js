// 关注页和公司页的星标。名单只存在读者自己浏览器的 localStorage（research-watch）里：
// 不发请求、不改地址、不写 cookie，服务器渲染的页面人人一样，不知道谁给哪家加了星。
// 没有脚本或 localStorage 用不了时，星标按钮一直藏着，页面照常是按最近动静排的整张表。
(function () {
  "use strict";
  var KEY = "research-watch";
  var LIMIT = 200;

  // 存的是 [{id: 公司编号, name: 公司名}]。名字只为在关注页列出「加了星、近期没动静」的公司，
  // 读回来时逐条核对，坏数据丢掉，不让一条坏值弄坏整页。
  function clean(raw) {
    var seen = {};
    var list = [];
    if (!Array.isArray(raw)) return list;
    raw.forEach(function (entry) {
      if (!entry || typeof entry !== "object") return;
      var id = Number(entry.id);
      if (!Number.isInteger(id) || id <= 0 || seen[id]) return;
      seen[id] = true;
      var name = typeof entry.name === "string" ? entry.name.slice(0, 60) : "";
      list.push({ id: id, name: name });
    });
    return list.slice(0, LIMIT);
  }

  function read() {
    try {
      var text = window.localStorage.getItem(KEY);
      return text ? clean(JSON.parse(text)) : [];
    } catch (e) {
      return [];
    }
  }

  function write(list) {
    try {
      window.localStorage.setItem(KEY, JSON.stringify(clean(list)));
      return true;
    } catch (e) {
      return false;
    }
  }

  function usable() {
    try {
      var probe = KEY + "-probe";
      window.localStorage.setItem(probe, "1");
      window.localStorage.removeItem(probe);
      return true;
    } catch (e) {
      return false;
    }
  }

  function starred(list, id) {
    return list.some(function (entry) { return entry.id === id; });
  }

  function toggle(id, name) {
    var list = read();
    if (starred(list, id)) {
      list = list.filter(function (entry) { return entry.id !== id; });
    } else {
      list.push({ id: id, name: name });
    }
    write(list);
  }

  function paintButtons(list) {
    document.querySelectorAll("[data-star]").forEach(function (button) {
      var on = starred(list, Number(button.getAttribute("data-star")));
      var name = button.getAttribute("data-star-name") || "";
      button.setAttribute("aria-pressed", on ? "true" : "false");
      button.setAttribute("aria-label", (on ? "取消星标：" : "加星：") + name);
      var label = button.querySelector("[data-star-label]");
      if (label) label.textContent = on ? "已加星" : "加星";
      button.hidden = false;
    });
  }

  // 关注页：加了星的挪到最前面，按服务器给的先后；取消星标的回到原来的位置。
  function arrange(list) {
    var board = document.querySelector("[data-watch-list]");
    if (!board) return;
    var rows = Array.prototype.slice.call(board.children);
    rows.forEach(function (row, index) {
      if (!row.hasAttribute("data-order")) row.setAttribute("data-order", String(index));
    });
    rows.sort(function (a, b) {
      var pinA = starred(list, Number(a.getAttribute("data-company"))) ? 0 : 1;
      var pinB = starred(list, Number(b.getAttribute("data-company"))) ? 0 : 1;
      if (pinA !== pinB) return pinA - pinB;
      return Number(a.getAttribute("data-order")) - Number(b.getAttribute("data-order"));
    });
    rows.forEach(function (row) {
      row.classList.toggle("is-starred", starred(list, Number(row.getAttribute("data-company"))));
      board.appendChild(row);
    });
  }

  // 关注页：加了星、近期没动静的公司不在表里，单列一行一个，链到公司页。名字用 textContent 写，不当 HTML。
  function paintQuiet(list) {
    var block = document.querySelector("[data-watch-quiet]");
    var holder = document.querySelector("[data-watch-quiet-list]");
    if (!block || !holder) return;
    var present = {};
    document.querySelectorAll("[data-watch-list] [data-company]").forEach(function (row) {
      present[Number(row.getAttribute("data-company"))] = true;
    });
    var quiet = list.filter(function (entry) { return !present[entry.id]; });
    while (holder.firstChild) holder.removeChild(holder.firstChild);
    quiet.forEach(function (entry) {
      var item = document.createElement("li");
      var link = document.createElement("a");
      link.href = "/companies/" + entry.id;
      link.textContent = entry.name || "公司 " + entry.id;
      var button = document.createElement("button");
      button.type = "button";
      button.className = "star-btn";
      button.setAttribute("data-star", String(entry.id));
      button.setAttribute("data-star-name", entry.name);
      var label = document.createElement("span");
      label.setAttribute("data-star-label", "");
      button.appendChild(label);
      item.appendChild(link);
      item.appendChild(button);
      holder.appendChild(item);
    });
    block.hidden = quiet.length === 0;
  }

  function paint() {
    var list = read();
    arrange(list);
    paintQuiet(list);
    paintButtons(list);
  }

  if (!usable()) return;
  document.querySelectorAll("[data-watch-note]").forEach(function (note) { note.hidden = false; });
  document.addEventListener("click", function (event) {
    var button = event.target.closest ? event.target.closest("[data-star]") : null;
    if (!button) return;
    event.preventDefault();
    toggle(Number(button.getAttribute("data-star")), button.getAttribute("data-star-name") || "");
    paint();
    // 挪行时焦点可能丢，键盘用户接着按还在这个按钮上。
    if (button.isConnected) button.focus();
  });
  // 另一个标签页里加了星，这一页跟着变。
  window.addEventListener("storage", function (event) {
    if (event.key === KEY) paint();
  });
  paint();
})();
