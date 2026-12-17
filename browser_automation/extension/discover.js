// Deep field discovery: every form control on the page (incl. open shadow roots and same-origin iframes).
(() => {
  if (window.__aetherDiscover) return;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const one = (t) => (t || "").replace(/\s+/g, " ").trim();
  const slug = (t) => one(t).toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "").slice(0, 50);
  const visible = (el) => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el); return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none"; };

  const cssPath = (el) => {
    if (el.id) return `#${CSS.escape(el.id)}`;
    const parts = [];
    let cur = el;
    while (cur && cur.nodeType === 1 && parts.length < 6) {
      let s = cur.tagName.toLowerCase();
      if (cur.getAttribute("name")) { parts.unshift(`${s}[name="${cur.getAttribute("name")}"]`); break; }
      const sib = cur.parentNode ? [...cur.parentNode.children].filter((x) => x.tagName === cur.tagName) : [];
      if (sib.length > 1) s += `:nth-of-type(${sib.indexOf(cur) + 1})`;
      parts.unshift(s);
      cur = cur.parentElement;
      if (cur && cur.id) { parts.unshift(`#${CSS.escape(cur.id)}`); break; }
    }
    return parts.join(" > ");
  };

  const labelFor = (el, doc) => {
    if (el.getAttribute("aria-label")) return one(el.getAttribute("aria-label"));
    const lb = el.getAttribute("aria-labelledby");
    if (lb) { const t = lb.split(" ").map((id) => doc.getElementById(id)?.innerText).filter(Boolean).join(" "); if (t) return one(t); }
    if (el.id) { const l = doc.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) return one(l.innerText); }
    const w = el.closest("label"); if (w) return one(w.innerText);
    const prev = el.previousElementSibling; if (prev && /^(LABEL|SPAN|B|STRONG|DIV)$/.test(prev.tagName) && one(prev.innerText).length < 80) return one(prev.innerText);
    return one(el.placeholder || el.title || el.name || el.id);
  };

  const sectionOf = (el) => {
    const fs = el.closest("fieldset");
    if (fs && fs.querySelector("legend")) return one(fs.querySelector("legend").innerText);
    let cur = el;
    while (cur && cur !== document.body) {
      let p = cur.previousElementSibling;
      while (p) { if (/^H[1-6]$/.test(p.tagName)) return one(p.innerText); const h = p.querySelector?.("h1,h2,h3,h4,h5,h6"); if (h) return one(h.innerText); p = p.previousElementSibling; }
      cur = cur.parentElement;
    }
    return null;
  };

  const collect = (root, out, frame) => {
    root.querySelectorAll("*").forEach((el) => {
      out.push({ el, frame });
      if (el.shadowRoot) collect(el.shadowRoot, out, frame);
      if (el.tagName === "IFRAME") { try { if (el.contentDocument) collect(el.contentDocument, out, el.src || "iframe"); } catch (e) { /* cross-origin */ } }
    });
    return out;
  };

  const FIELD = 'input,select,textarea,[contenteditable="true"],[role="textbox"],[role="combobox"],[role="checkbox"],[role="switch"],[role="radio"],[role="listbox"],[role="slider"],[role="spinbutton"]';
  const BUTTON = 'button,input[type="submit"],input[type="button"],input[type="reset"],[role="button"]';

  window.__aetherDiscover = async () => {
    document.querySelectorAll("details:not([open])").forEach((d) => { d.open = true; });
    const h = Math.min(document.body.scrollHeight, 30000);
    for (let y = 0; y < h; y += 900) { window.scrollTo(0, y); await sleep(100); }
    window.scrollTo(0, 0);
    await sleep(300);

    const nodes = collect(document, [], null);
    const forms = [...document.forms].map((f, i) => ({ index: i, name: f.getAttribute("name") || f.id || null, action: f.action || null, method: (f.method || "get").toLowerCase() }));
    const fields = [];
    const groups = {};
    const keys = new Set();
    const uniqueKey = (k) => { let key = k || "field"; let n = 2; while (keys.has(key)) key = `${k}_${n++}`; keys.add(key); return key; };
    let hidden = 0;

    for (const { el, frame } of nodes) {
      if (!el.matches(FIELD) || el.closest("[data-agent-ignore]")) continue;
      const doc = el.ownerDocument;
      const tag = el.tagName.toLowerCase();
      const type = tag === "input" ? (el.type || "text") : tag === "select" ? (el.multiple ? "multiselect" : "select") : tag === "textarea" ? "textarea" : el.getAttribute("role") || "editable";
      if (type === "hidden") { hidden++; continue; }
      if (["submit", "button", "reset", "image"].includes(type)) continue;
      const formIdx = el.form ? [...document.forms].indexOf(el.form) : null;
      if ((type === "radio" || type === "checkbox") && el.name && doc.querySelectorAll(`input[name="${CSS.escape(el.name)}"]`).length > 1) {
        const gk = `${type}:${el.name}:${formIdx}`;
        if (!groups[gk]) {
          const legend = el.closest("fieldset")?.querySelector("legend");
          groups[gk] = { key: uniqueKey(slug(el.name)), label: one(legend?.innerText) || el.name, type: type === "radio" ? "radio_group" : "checkbox_group", tag, name: el.name, id: null,
            selector: `input[name="${el.name}"]`, required: false, options: [], form: formIdx, section: sectionOf(el), frame, visible: false, default: type === "radio" ? null : [] };
          fields.push(groups[gk]);
        }
        const g = groups[gk];
        g.options.push({ value: el.value, label: labelFor(el, doc) });
        g.required = g.required || el.required;
        g.visible = g.visible || visible(el);
        if (el.checked) g.default = type === "radio" ? el.value : [...g.default, el.value];
        continue;
      }
      const label = labelFor(el, doc);
      const f = {
        key: uniqueKey(slug(el.name || el.id || label)), label, type, tag, name: el.getAttribute("name"), id: el.id || null, selector: cssPath(el),
        required: !!(el.required || el.getAttribute("aria-required") === "true"), placeholder: el.getAttribute("placeholder"),
        form: formIdx, section: sectionOf(el), frame, visible: visible(el),
        default: type === "checkbox" ? el.checked : tag === "select" ? el.value : (el.value ?? el.innerText ?? ""),
      };
      ["pattern", "min", "max", "maxlength", "minlength", "step", "autocomplete", "accept"].forEach((a) => { if (el.getAttribute(a)) f[a] = el.getAttribute(a); });
      if (tag === "select") f.options = [...el.options].map((o) => ({ value: o.value, label: one(o.text) }));
      if (el.getAttribute("role") === "combobox" || el.getAttribute("aria-haspopup") === "listbox") f.note = "custom dropdown: options appear when opened";
      fields.push(f);
    }

    const buttons = nodes.filter(({ el }) => el.matches(BUTTON) && !el.closest("[data-agent-ignore]") && visible(el)).slice(0, 80).map(({ el }) => ({
      label: one(el.innerText || el.value || el.getAttribute("aria-label")), type: el.getAttribute("type") || (el.tagName === "BUTTON" ? "submit" : "button"),
      selector: cssPath(el), form: el.form ? [...document.forms].indexOf(el.form) : null,
    })).filter((b) => b.label);

    forms.forEach((f) => { f.fields = fields.filter((x) => x.form === f.index).length; });
    return {
      url: location.href, title: document.title, discovered_at: new Date().toISOString(), forms, fields, buttons,
      counts: { fields: fields.length, required: fields.filter((f) => f.required).length, forms: forms.length, buttons: buttons.length, hidden_inputs: hidden },
    };
  };
})();
