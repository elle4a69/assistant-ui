const SELECTOR =
  'a[href],button,input,select,textarea,[role="button"],[role="link"],[role="tab"],[role="checkbox"],[role="switch"],[role="radio"],[role="combobox"],[role="option"],[role="menuitem"],[contenteditable="true"]';

let counter = 0;

const isVisible = (el) => {
  if (el.type === "hidden") return false;
  const r = el.getBoundingClientRect();
  const s = window.getComputedStyle(el);
  return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none";
};

const clean = (t, n = 80) => (t || "").replace(/\s+/g, " ").trim().slice(0, n);

export const labelFor = (el) => {
  if (el.getAttribute("aria-label")) return el.getAttribute("aria-label");
  if (el.getAttribute("aria-labelledby")) {
    const l = document.getElementById(el.getAttribute("aria-labelledby"));
    if (l) return clean(l.innerText);
  }
  if (el.id) {
    const l = document.querySelector(`label[for="${el.id}"]`);
    if (l) return clean(l.innerText);
  }
  const wrap = el.closest("label");
  if (wrap) return clean(wrap.innerText);
  return clean(el.placeholder || el.innerText || el.value || el.name || el.title);
};

export const refOf = (el) => {
  if (el.dataset.testid) return el.dataset.testid;
  if (!el.dataset.agentRef) el.dataset.agentRef = `e${++counter}`;
  return el.dataset.agentRef;
};

export const findByRef = (ref) =>
  document.querySelector(`[data-testid="${CSS.escape(ref)}"]`) ||
  document.querySelector(`[data-agent-ref="${CSS.escape(ref)}"]`);

const describe = (el) => {
  const tag = el.tagName.toLowerCase();
  const d = { ref: refOf(el), tag, label: labelFor(el) };
  if (el.type && tag === "input") d.type = el.type;
  if (el.getAttribute("role")) d.role = el.getAttribute("role");
  if (el.name) d.name = el.name;
  if (["input", "textarea", "select"].includes(tag) && !["checkbox", "radio"].includes(el.type)) d.value = el.value;
  if (["checkbox", "radio"].includes(el.type)) { d.checked = el.checked; d.value = el.value; }
  if (el.getAttribute("aria-checked")) d.checked = el.getAttribute("aria-checked") === "true";
  if (tag === "select") d.options = [...el.options].map((o) => ({ value: o.value, label: clean(o.text) }));
  if (tag === "a") d.href = el.getAttribute("href");
  if (el.dataset.agentKind) d.kind = el.dataset.agentKind;
  if (d.role === "combobox" || d.kind) { d.value = clean(el.innerText); d.expanded = el.getAttribute("aria-expanded") === "true"; }
  if (el.required) d.required = true;
  if (el.disabled) d.disabled = true;
  return d;
};

export const scanPage = ({ routes = [], contentSelector = "main" } = {}) => {
  const elements = [...document.querySelectorAll(SELECTOR)]
    .filter((el) => !el.closest('[data-agent-ignore],[aria-hidden="true"]') && isVisible(el))
    .slice(0, 200)
    .map(describe);
  const content = document.querySelector(contentSelector) || document.body;
  return {
    path: window.location.pathname,
    title: document.title,
    routes,
    page_text: clean(content.innerText, 5000),
    notifications: [...document.querySelectorAll('[data-sonner-toast],[role="alert"],[role="status"]')]
      .map((n) => clean(n.innerText, 200)).filter(Boolean),
    elements,
  };
};
