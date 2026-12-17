(() => {
  if (window.__aetherAgent) return;

  const BASE_SEL = 'a[href],button,input,select,textarea,summary,[role="button"],[role="link"],[role="tab"],[role="checkbox"],[role="switch"],[role="radio"],[role="combobox"],[role="option"],[role="menuitem"],[role="menuitemcheckbox"],[role="menuitemradio"],[contenteditable="true"],[onclick]';

  // Comprehensive selectors for dynamic dropdowns, pop-downs, autocomplete suggestions, and floating menus
  const DROPDOWN_ITEM_SEL = [
    '[role="option"]',
    '[role="menuitem"]',
    '[role="treeitem"]',
    '[role="listbox"] > *',
    '[role="listbox"] li',
    '[role="listbox"] div',
    '[role="listbox"] tr',
    '[role="menu"] > *',
    'ul.suggestions > li',
    'ul.suggestions > *',
    '.autocomplete-suggestions > *',
    '.autocomplete-suggestion',
    '.autocomplete-item',
    '.autocomplete-row',
    '.dropdown-menu > *',
    '.dropdown-item',
    '.sinosrch-results li',
    '.sinosrch-results tr',
    '.sinosrch-results a',
    '.sinosrch-results div',
    '.sinosrch-suggest *',
    '[class*="sinosrch"] li',
    '[class*="sinosrch"] a',
    '[class*="sinosrch"] tr',
    '[class*="sinosrch"] div',
    '[class*="autocomplete"] li',
    '[class*="autocomplete"] [role="option"]',
    '[class*="autocomplete"] .item',
    '[class*="suggestion"] li',
    '[class*="suggestion"] div',
    '[class*="suggestion"] a',
    '[class*="suggest-item"]',
    '[class*="suggest_item"]',
    '[class*="typeahead"] li',
    '[class*="typeahead"] a',
    '[class*="typeahead"] div',
    '.tt-suggestion',
    '.pac-item',
    '.ui-autocomplete li',
    '.awesomplete li',
    '[class*="search-result"] li',
    '[class*="search-result"] a',
    '[class*="popdown"] li',
    '[class*="popdown"] a',
    '[class*="popover"] [role="option"]',
    '[class*="popover"] li',
    '[class*="popover"] a'
  ].join(',');

  let n = 0;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const clean = (t, k = 120) => (t || "").replace(/\s+/g, " ").trim().slice(0, k);

  const vis = (el) => {
    if (!el || el.type === "hidden") return false;
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    if (s.visibility === "hidden" || s.display === "none" || s.opacity === "0") return false;
    return (r.width > 0 && r.height > 0) || (el.hasChildNodes() && (el.innerText || el.textContent || "").trim().length > 0);
  };

  const isSuggestionEl = (el) => {
    if (!el) return false;
    const r = el.getAttribute ? el.getAttribute("role") : null;
    if (r === "option" || r === "menuitem") return true;
    if (el.closest) {
      if (el.closest('[role="listbox"], [role="menu"], ul.suggestions, .autocomplete-suggestions, .dropdown-menu, .sinosrch-results, [class*="autocomplete"], [class*="suggestion"], [class*="typeahead"], [class*="sinosrch"], [class*="popdown"]')) {
        return true;
      }
    }
    const cls = typeof el.className === "string" ? el.className : "";
    return /suggestion|autocomplete|dropdown-item|typeahead|sinosrch|popdown/i.test(cls);
  };

  const labelFor = (el) => {
    if (!el) return "";
    if (el.getAttribute && el.getAttribute("aria-label")) return clean(el.getAttribute("aria-label"));
    if (el.id) {
      try {
        const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
        if (l) return clean(l.innerText || l.textContent);
      } catch (e) {}
    }
    const w = el.closest ? el.closest("label") : null;
    if (w) return clean(w.innerText || w.textContent);
    return clean(el.placeholder || el.innerText || el.textContent || el.value || el.name || el.title || el.alt);
  };

  const scan = (maxText = 15000) => {
    // 1. Dynamic pop-down & autocomplete suggestion items (high priority)
    const suggestionEls = [...document.querySelectorAll(DROPDOWN_ITEM_SEL)].filter(vis);

    // 2. Base interactive elements
    const baseEls = [...document.querySelectorAll(BASE_SEL)].filter(vis);

    // 3. Floating overlays with absolute/fixed positioning
    const floatingEls = [...document.querySelectorAll('div[style*="position: absolute"], div[style*="position: fixed"], [class*="overlay"], [class*="modal"], [class*="dialog"]')]
      .filter(vis)
      .flatMap((container) => [...container.querySelectorAll('li, a, button, tr, [role="option"]')].filter(vis));

    const seen = new Set();
    const orderedEls = [];

    // Prioritize activeElement if it's an input/combobox
    const active = document.activeElement;
    if (active && vis(active) && ["input", "textarea", "select"].includes(active.tagName.toLowerCase())) {
      seen.add(active);
      orderedEls.push(active);
    }

    // Add suggestions & floating items first so they are NEVER truncated by the element limit
    for (const el of [...suggestionEls, ...floatingEls]) {
      if (!seen.has(el)) {
        seen.add(el);
        orderedEls.push(el);
      }
    }

    // Add base interactive elements
    for (const el of baseEls) {
      if (!seen.has(el)) {
        seen.add(el);
        orderedEls.push(el);
      }
    }

    const elements = orderedEls.slice(0, 500).map((el) => {
      if (!el.dataset.agentRef) el.dataset.agentRef = `e${++n}`;
      const tag = el.tagName.toLowerCase();
      let rawLabel = labelFor(el);
      const isSugg = isSuggestionEl(el);
      let roleAttr = el.getAttribute ? el.getAttribute("role") : null;
      if (isSugg && !roleAttr) roleAttr = "option";

      let finalLabel = rawLabel;
      if (isSugg && !rawLabel.toLowerCase().includes("suggestion") && !rawLabel.toLowerCase().includes("option")) {
        finalLabel = `[Suggestion] ${rawLabel}`.trim();
      }

      const d = { ref: el.dataset.agentRef, tag, label: finalLabel };
      if (tag === "input") d.type = el.type;
      if (roleAttr) d.role = roleAttr;
      if (isSugg) d.is_suggestion = true;
      if (el.name) d.name = el.name;
      if (["input", "textarea", "select"].includes(tag) && !["checkbox", "radio"].includes(el.type)) d.value = clean(el.value, 200);
      if (["checkbox", "radio"].includes(el.type)) d.checked = el.checked;
      if (tag === "select") d.options = [...el.options].slice(0, 40).map((o) => clean(o.text, 60));
      if (tag === "a") d.href = clean(el.href, 200);
      if (el.disabled) d.disabled = true;
      const r = el.getBoundingClientRect();
      if (r.bottom < 0 || r.top > innerHeight) d.offscreen = true;
      return d;
    });

    return {
      url: location.href,
      title: document.title,
      page_text: clean(document.body ? (document.body.innerText || document.body.textContent) : "", maxText),
      elements
    };
  };

  let host;
  const root = () => {
    if (host && host.isConnected) return host.shadowRoot;
    host = document.createElement("div");
    host.style.cssText = "position:fixed;inset:0;pointer-events:none;z-index:2147483647";
    const sr = host.attachShadow({ mode: "open" });
    sr.innerHTML = `<style>
      .hl{position:fixed;border:2px solid #06B6D4;border-radius:6px;box-shadow:0 0 0 4px rgba(6,182,212,.18),0 0 22px rgba(6,182,212,.55);transition:all .35s ease}
      .tag{position:absolute;top:-24px;left:-2px;white-space:nowrap;font:600 11px monospace;background:#06B6D4;color:#04111a;padding:3px 8px;border-radius:4px}
      .cur{position:fixed;width:26px;height:26px;transition:left .45s cubic-bezier(.2,.8,.2,1),top .45s cubic-bezier(.2,.8,.2,1);filter:drop-shadow(0 0 8px rgba(56,189,248,.9))}
    </style><div class="hl" style="display:none"><span class="tag"></span></div>
    <svg class="cur" viewBox="0 0 24 24" style="left:50%;top:40%"><path d="M4 2l16 9-7 2-3 7z" fill="#38BDF8" stroke="#E0F2FE" stroke-width="1.5"/></svg>`;
    document.documentElement.appendChild(host);
    return sr;
  };
  const point = (el, label) => {
    if (!el || typeof el.getBoundingClientRect !== "function") return;
    const r = el.getBoundingClientRect(), sr = root();
    const hl = sr.querySelector(".hl");
    Object.assign(hl.style, { display: "block", left: `${r.left - 4}px`, top: `${r.top - 4}px`, width: `${r.width + 8}px`, height: `${r.height + 8}px` });
    sr.querySelector(".tag").textContent = `Agent · ${label}`.slice(0, 60);
    Object.assign(sr.querySelector(".cur").style, { left: `${r.left + Math.min(r.width / 2, 50)}px`, top: `${r.top + r.height / 2}px` });
  };
  const clear = () => { if (host && host.shadowRoot) host.shadowRoot.querySelector(".hl").style.display = "none"; };

  const protoFor = (el) => el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : el.tagName === "SELECT" ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
  const setValue = (el, v) => {
    try {
      const proto = protoFor(el);
      const desc = Object.getOwnPropertyDescriptor(proto, "value");
      if (desc && desc.set) {
        desc.set.call(el, v);
      } else {
        el.value = v;
      }
    } catch (e) {
      el.value = v;
    }
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
  };

  const realClick = (el) => {
    const r = el.getBoundingClientRect();
    const o = { bubbles: true, cancelable: true, composed: true, clientX: r.left + r.width / 2, clientY: r.top + r.height / 2, button: 0, buttons: 1, pointerId: 1, pointerType: "mouse", isPrimary: true, view: window };
    el.dispatchEvent(new PointerEvent("pointermove", o));
    el.dispatchEvent(new PointerEvent("pointerdown", o));
    el.dispatchEvent(new MouseEvent("mousedown", o));
    el.dispatchEvent(new PointerEvent("pointerup", { ...o, buttons: 0 }));
    el.dispatchEvent(new MouseEvent("mouseup", { ...o, buttons: 0 }));
    el.click();
  };

  const humanClickAndFocus = (el) => {
    if (!el) return;
    try {
      el.scrollIntoView({ behavior: "instant", block: "center" });
    } catch (e) {
      try { el.scrollIntoView(); } catch (e2) {}
    }
    const r = el.getBoundingClientRect();
    const clientX = r.left + Math.max(2, Math.min(r.width / 2, 20));
    const clientY = r.top + Math.max(2, r.height / 2);
    const o = {
      bubbles: true,
      cancelable: true,
      composed: true,
      view: window,
      clientX,
      clientY,
      button: 0,
      buttons: 1,
      pointerId: 1,
      pointerType: "mouse",
      isPrimary: true
    };
    el.dispatchEvent(new PointerEvent("pointermove", o));
    el.dispatchEvent(new PointerEvent("pointerdown", o));
    el.dispatchEvent(new MouseEvent("mousedown", o));
    if (typeof el.focus === "function") el.focus();
    el.dispatchEvent(new PointerEvent("pointerup", { ...o, buttons: 0 }));
    el.dispatchEvent(new MouseEvent("mouseup", { ...o, buttons: 0 }));
    el.dispatchEvent(new MouseEvent("click", { ...o, buttons: 0 }));
  };

  const KEY_META = {
    Enter: { keyCode: 13, which: 13, code: "Enter", charCode: 13 },
    Tab: { keyCode: 9, which: 9, code: "Tab", charCode: 0 },
    Escape: { keyCode: 27, which: 27, code: "Escape", charCode: 0 },
    ArrowDown: { keyCode: 40, which: 40, code: "ArrowDown", charCode: 0 },
    ArrowUp: { keyCode: 38, which: 38, code: "ArrowUp", charCode: 0 },
    ArrowLeft: { keyCode: 37, which: 37, code: "ArrowLeft", charCode: 0 },
    ArrowRight: { keyCode: 39, which: 39, code: "ArrowRight", charCode: 0 },
    Backspace: { keyCode: 8, which: 8, code: "Backspace", charCode: 0 },
    Delete: { keyCode: 46, which: 46, code: "Delete", charCode: 0 },
    Space: { keyCode: 32, which: 32, code: "Space", key: " ", charCode: 32 },
    Home: { keyCode: 36, which: 36, code: "Home", charCode: 0 },
    End: { keyCode: 35, which: 35, code: "End", charCode: 0 }
  };

  const dispatchKey = (el, k) => {
    if (!el) return;
    const meta = KEY_META[k] || {
      keyCode: k.length === 1 ? k.charCodeAt(0) : 0,
      which: k.length === 1 ? k.charCodeAt(0) : 0,
      code: k.length === 1 ? `Key${k.toUpperCase()}` : k,
      charCode: k.length === 1 ? k.charCodeAt(0) : 0
    };
    const keyName = meta.key || k;
    const evtInit = {
      key: keyName,
      code: meta.code || k,
      keyCode: meta.keyCode,
      which: meta.which,
      charCode: meta.charCode,
      bubbles: true,
      cancelable: true,
      composed: true,
      view: window
    };

    try {
      el.dispatchEvent(new KeyboardEvent("keydown", evtInit));
      if (keyName === "Enter" || keyName.length === 1) {
        el.dispatchEvent(new KeyboardEvent("keypress", evtInit));
      }
      el.dispatchEvent(new KeyboardEvent("keyup", evtInit));
    } catch (e) {}
  };

  const submitForm = (el) => {
    if (!el) return;
    if (el.form) {
      try {
        if (typeof el.form.requestSubmit === "function") {
          el.form.requestSubmit();
          return;
        }
      } catch (err) {}
      try {
        if (typeof el.form.submit === "function") {
          el.form.submit();
          return;
        }
      } catch (e) {}
    }
    const form = el.closest ? el.closest("form") : null;
    if (form) {
      try {
        if (typeof form.requestSubmit === "function") {
          form.requestSubmit();
          return;
        }
      } catch (err) {}
      try {
        if (typeof form.submit === "function") {
          form.submit();
          return;
        }
      } catch (e) {}
      const btn = form.querySelector('button[type="submit"], input[type="submit"]');
      if (btn) {
        realClick(btn);
      }
    }
  };

  const norm = (t) => (t || "").replace(/\s+/g, " ").trim().toLowerCase();

  const exec = async (a) => {
    try {
      const t = a.type;
      if (t === "scroll" && !a.ref) {
        window.scrollBy({ top: a.direction === "up" ? -700 : 700, behavior: "smooth" });
        await sleep(700);
        return { ok: true, result: `Scrolled ${a.direction || "down"}` };
      }
      if (t === "wait") {
        await sleep(Math.min(a.ms || 1000, 5000));
        return { ok: true, result: "Waited" };
      }
      if (t === "press") {
        const targetKey = a.key || "Enter";
        let el = a.ref ? document.querySelector(`[data-agent-ref="${a.ref}"]`) : null;
        if (!el) el = document.activeElement || document.body;

        if (el && typeof el.focus === "function" && el !== document.body) {
          humanClickAndFocus(el);
        }

        const label = labelFor(el);
        point(el, `press ${targetKey}`);
        await sleep(150);

        dispatchKey(el, targetKey);

        if (targetKey === "Enter") {
          submitForm(el);
        }
        await sleep(250);
        clear();
        return { ok: true, result: `Pressed ${targetKey} on ${label || el.tagName.toLowerCase()}` };
      }
      const el = document.querySelector(`[data-agent-ref="${a.ref}"]`);
      if (!el) return { ok: false, error: `Element ${a.ref} not found` };
      const label = labelFor(el);
      el.scrollIntoView({ block: "center", behavior: "smooth" });
      await sleep(350);
      point(el, `${t} ${label}`);
      await sleep(500);
      let result = "";
      if (t === "scroll") {
        result = `Scrolled to ${label}`;
      } else if (t === "click") {
        const tag = el.tagName.toLowerCase();
        if (["input", "textarea", "select"].includes(tag) || el.getAttribute("role") === "combobox") {
          humanClickAndFocus(el);
        } else {
          realClick(el);
        }
        result = `Clicked ${label}`;
      } else if (t === "type") {
        // Physical human click and focus sequence to trigger autocomplete/dropdown listeners
        humanClickAndFocus(el);
        await sleep(120);

        const text = String(a.text ?? "");
        if (el.isContentEditable) {
          el.textContent = "";
          for (const ch of text) {
            el.textContent += ch;
            dispatchKey(el, ch);
            el.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: ch }));
            await sleep(35);
          }
        } else {
          setValue(el, "");
          let cur = "";
          for (const ch of text) {
            cur += ch;
            dispatchKey(el, ch);
            setValue(el, cur);
            await sleep(35);
          }
        }
        // Brief settle for dynamic AJAX autocomplete pop-down to render
        await sleep(250);

        result = `Typed "${text}" into ${label}`;
        if (a.submit) {
          await sleep(100);
          dispatchKey(el, "Enter");
          submitForm(el);
          result += ` and submitted`;
        }
      } else if (t === "select") {
        const v = norm(a.value);
        if (el.tagName === "SELECT") {
          const opt = [...el.options].find((o) => norm(o.value) === v || norm(o.text) === v) || [...el.options].find((o) => norm(o.text).includes(v));
          if (!opt) return { ok: false, error: `Option "${a.value}" not found` };
          setValue(el, opt.value);
        } else {
          realClick(el);
          await sleep(450);
          const opts = [...document.querySelectorAll('[role="option"],[role="menuitem"],.dropdown-item,ul.suggestions li,.autocomplete-suggestion')].filter(vis);
          const opt = opts.find((o) => norm(o.textContent) === v) || opts.find((o) => norm(o.textContent).includes(v));
          if (!opt) return { ok: false, error: `Option "${a.value}" not found` };
          point(opt, `select ${opt.textContent.trim()}`);
          await sleep(400);
          realClick(opt);
        }
        result = `Selected "${a.value}" in ${label}`;
      } else if (t === "check") {
        const want = a.checked !== false;
        const cur = el.checked ?? el.getAttribute("aria-checked") === "true";
        if (cur !== want) realClick(el);
        result = `${want ? "Checked" : "Unchecked"} ${label}`;
      } else return { ok: false, error: `Unknown action ${t}` };
      await sleep(300);
      clear();
      return { ok: true, result };
    } catch (e) {
      return { ok: false, error: e.message };
    }
  };

  window.__aetherAgent = { scan, exec, clear, point };
})();
