OVERLAY_JS = r"""
(() => {
  if (window.__agentInit) return;
  window.__agentInit = true;
  let n = 0;

  const BASE_SEL = 'a[href],button,input,select,textarea,summary,[role="button"],[role="link"],[role="tab"],[role="checkbox"],[role="switch"],[role="radio"],[role="combobox"],[role="option"],[role="menuitem"],[role="menuitemcheckbox"],[role="menuitemradio"],[contenteditable="true"],[onclick]';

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

  window.__agentScan = (maxText) => {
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
  window.__agentPoint = (ref, label) => {
    const el = document.querySelector(`[data-agent-ref="${ref}"]`);
    if (!el) return false;
    el.scrollIntoView({ block: "center", inline: "center" });
    const r = el.getBoundingClientRect(), sr = root();
    const hl = sr.querySelector(".hl");
    Object.assign(hl.style, { display: "block", left: `${r.left - 4}px`, top: `${r.top - 4}px`, width: `${r.width + 8}px`, height: `${r.height + 8}px` });
    sr.querySelector(".tag").textContent = `Agent · ${label || ""}`.slice(0, 60);
    Object.assign(sr.querySelector(".cur").style, { left: `${r.left + Math.min(r.width / 2, 50)}px`, top: `${r.top + r.height / 2}px` });
    return true;
  };
  window.__agentClear = () => { if (host && host.shadowRoot) host.shadowRoot.querySelector(".hl").style.display = "none"; };
})();
"""
