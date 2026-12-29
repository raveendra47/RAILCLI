/* Turns every <select> inside .field into a styled, searchable dropdown.
   Keeps .value and .selectedIndex synchronized with the native <select>. */
(() => {
  "use strict";
  const valueDesc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value");
  const indexDesc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "selectedIndex");
  const mk = (tag, cls) => Object.assign(document.createElement(tag), { className: cls });

  function enhance(sel) {
    const wrap = mk("div", "dd");
    const btn = mk("button", "dd-btn");
    const panel = mk("div", "dd-panel");
    const search = mk("input", "dd-search");
    const list = mk("div", "dd-list");
    btn.type = "button";
    btn.setAttribute("aria-haspopup", "listbox");
    btn.setAttribute("aria-expanded", "false");
    search.type = "search";
    search.placeholder = "Search…";
    search.setAttribute("aria-label", "Search options");
    list.setAttribute("role", "listbox");
    panel.append(search, list);
    sel.before(wrap);
    wrap.append(btn, panel, sel);
    sel.classList.add("dd-native");
    sel.tabIndex = -1;
    sel.setAttribute("aria-hidden", "true");

    const opts = () => [...sel.options].filter((o) => o.value);
    const split = (text) => {
      const i = text.indexOf(" - ");
      return i > 0 && i <= 8 ? [text.slice(0, i), text.slice(i + 3)] : ["", text];
    };
    const esc = (s) =>
      String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

    function refresh() {
      const cur = sel.selectedOptions[0];
      const has = cur && cur.value;
      const [code, name] = has
        ? split(cur.textContent.trim())
        : ["", (cur || sel.options[0] || {}).textContent || "Select"];
      btn.innerHTML = `<span class="dd-val${has ? "" : " ph"}">${code ? `<b>${esc(code)}</b>` : ""}${esc(name)}</span><svg viewBox="0 0 12 8" aria-hidden="true"><path d="M1 1.5 6 6.5l5-5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
      btn.disabled = !opts().length;
      search.hidden = opts().length < 9;
      if (wrap.classList.contains("open")) renderList();
    }

    function renderList() {
      const q = search.value.trim().toLowerCase();
      const rows = opts().filter((o) => !q || o.textContent.toLowerCase().includes(q));
      list.innerHTML = rows.length
        ? rows
            .map((o) => {
              const [code, name] = split(o.textContent.trim());
              return `<button type="button" class="dd-opt${o.disabled ? " off" : ""}" role="option" data-v="${esc(o.value)}" aria-selected="${o.selected}" ${o.disabled ? "disabled" : ""}>
                ${code ? `<b>${esc(code)}</b>` : ""}<span>${esc(name)}</span>${o.dataset.sub ? `<em>${esc(o.dataset.sub)}</em>` : ""}</button>`;
            })
            .join("")
        : `<div class="dd-none">No match</div>`;
    }

    function open() {
      document.querySelectorAll(".dd.open").forEach((d) => d !== wrap && d.classList.remove("open"));
      panel.style.marginLeft = "";
      wrap.classList.add("open");
      // Keep the panel inside the viewport: shift left if it would spill past
      // the right edge (panels are min-width:240px, wider than narrow fields).
      const rect = panel.getBoundingClientRect();
      const gutter = 8;
      const shiftRight = gutter - rect.left;
      const shiftLeft = rect.right - (window.innerWidth - gutter);
      if (shiftLeft > 0) panel.style.marginLeft = `${-Math.min(shiftLeft, Math.max(rect.left - gutter, 0))}px`;
      else if (shiftRight > 0) panel.style.marginLeft = `${shiftRight}px`;
      btn.setAttribute("aria-expanded", "true");
      search.value = "";
      renderList();
      (search.hidden ? list.querySelector("[aria-selected=true]") || list.querySelector(".dd-opt:not(.off)") : search)?.focus();
      list.querySelector("[aria-selected=true]")?.scrollIntoView({ block: "center" });
    }

    function close(refocus) {
      wrap.classList.remove("open");
      btn.setAttribute("aria-expanded", "false");
      if (refocus) btn.focus();
    }

    function pick(v) {
      valueDesc.set.call(sel, v);
      sel.dispatchEvent(new Event("change", { bubbles: true }));
      refresh();
      close(true);
    }

    btn.addEventListener("click", () => (wrap.classList.contains("open") ? close() : open()));
    btn.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        open();
      }
    });
    search.addEventListener("input", renderList);
    panel.addEventListener("click", (e) => {
      const o = e.target.closest(".dd-opt");
      if (o) pick(o.dataset.v);
    });
    panel.addEventListener("keydown", (e) => {
      const items = [...list.querySelectorAll(".dd-opt:not(.off)")];
      const i = items.indexOf(document.activeElement);
      if (e.key === "Escape") {
        e.preventDefault();
        close(true);
      } else if (e.key === "ArrowDown") {
        e.preventDefault();
        (items[i + 1] || items[0])?.focus();
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        (i > 0 ? items[i - 1] : search.hidden ? items.at(-1) : search).focus();
      } else if (e.key === "Enter" && document.activeElement === search && items[0]) {
        e.preventDefault();
        pick(items[0].dataset.v);
      }
    });
    document.addEventListener("click", (e) => {
      if (!wrap.contains(e.target)) close();
    });

    new MutationObserver(refresh).observe(sel, { childList: true, subtree: true, attributes: true });
    Object.defineProperty(sel, "value", {
      configurable: true,
      get() {
        return valueDesc.get.call(sel);
      },
      set(v) {
        valueDesc.set.call(sel, v);
        refresh();
      }
    });
    Object.defineProperty(sel, "selectedIndex", {
      configurable: true,
      get() {
        return indexDesc.get.call(sel);
      },
      set(i) {
        indexDesc.set.call(sel, i);
        refresh();
      }
    });
    refresh();
  }

  document.querySelectorAll(".field select").forEach(enhance);
})();