export interface RouteInfo {
  path: string;
  label: string;
  description?: string;
}

export interface ScannedElement {
  ref: string;
  tag: string;
  label: string;
  type?: string;
  role?: string;
  name?: string;
  value?: string;
  checked?: boolean;
  options?: Array<{ value: string; label: string }>;
  href?: string | null;
  kind?: string;
  expanded?: boolean;
  required?: boolean;
  disabled?: boolean;
}

export interface PageState {
  path: string;
  title: string;
  routes: RouteInfo[];
  page_text: string;
  notifications: string[];
  elements: ScannedElement[];
}

const SELECTOR =
  'a[href],button,input,select,textarea,[role="button"],[role="link"],[role="tab"],[role="checkbox"],[role="switch"],[role="radio"],[role="combobox"],[role="option"],[role="menuitem"],[contenteditable="true"]';

let counter = 0;

const isVisible = (el: HTMLElement): boolean => {
  if ((el as HTMLInputElement).type === 'hidden') return false;
  const r = el.getBoundingClientRect();
  const s = window.getComputedStyle(el);
  return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none';
};

const clean = (t: string | null | undefined, n = 80): string =>
  (t || '').replace(/\s+/g, ' ').trim().slice(0, n);

export const labelFor = (el: HTMLElement): string => {
  const ariaLabel = el.getAttribute('aria-label');
  if (ariaLabel) return ariaLabel;
  const labelledBy = el.getAttribute('aria-labelledby');
  if (labelledBy) {
    const l = document.getElementById(labelledBy);
    if (l) return clean(l.innerText);
  }
  if (el.id) {
    const l = document.querySelector<HTMLElement>(`label[for="${CSS.escape(el.id)}"]`);
    if (l) return clean(l.innerText);
  }
  const wrap = el.closest('label');
  if (wrap) return clean(wrap.innerText);
  const input = el as HTMLInputElement;
  return clean(input.placeholder || el.innerText || input.value || input.name || el.title);
};

export const refOf = (el: HTMLElement): string => {
  if (el.dataset.testid) return el.dataset.testid;
  if (!el.dataset.agentRef) el.dataset.agentRef = `e${++counter}`;
  return el.dataset.agentRef;
};

export const findByRef = (ref: string): HTMLElement | null =>
  document.querySelector<HTMLElement>(`[data-testid="${CSS.escape(ref)}"]`) ||
  document.querySelector<HTMLElement>(`[data-agent-ref="${CSS.escape(ref)}"]`);

const describe = (el: HTMLElement): ScannedElement => {
  const tag = el.tagName.toLowerCase();
  const input = el as HTMLInputElement;
  const d: ScannedElement = { ref: refOf(el), tag, label: labelFor(el) };
  if (input.type && tag === 'input') d.type = input.type;
  const role = el.getAttribute('role');
  if (role) d.role = role;
  if (input.name) d.name = input.name;
  if (['input', 'textarea', 'select'].includes(tag) && !['checkbox', 'radio'].includes(input.type)) {
    d.value = input.value;
  }
  if (tag === 'input' && ['checkbox', 'radio'].includes(input.type)) {
    d.checked = input.checked;
    d.value = input.value;
  }
  const ariaChecked = el.getAttribute('aria-checked');
  if (ariaChecked) d.checked = ariaChecked === 'true';
  if (tag === 'select') {
    const sel = el as HTMLSelectElement;
    d.options = Array.from(sel.options).map((o) => ({ value: o.value, label: clean(o.text) }));
  }
  if (tag === 'a') d.href = el.getAttribute('href');
  if (el.dataset.agentKind) d.kind = el.dataset.agentKind;
  if (d.role === 'combobox' || d.kind) {
    d.value = clean(el.innerText);
    d.expanded = el.getAttribute('aria-expanded') === 'true';
  }
  if (input.required) d.required = true;
  if (input.disabled) d.disabled = true;
  return d;
};

export const scanPage = ({
  routes = [],
  contentSelector = 'main',
}: {
  routes?: RouteInfo[];
  contentSelector?: string;
} = {}): PageState => {
  const elements = Array.from(document.querySelectorAll<HTMLElement>(SELECTOR))
    .filter((el) => !el.closest('[data-agent-ignore],[aria-hidden="true"]') && isVisible(el))
    .slice(0, 200)
    .map(describe);

  const content = document.querySelector<HTMLElement>(contentSelector) || document.body;
  const notifications = Array.from(
    document.querySelectorAll<HTMLElement>('[data-sonner-toast],[role="alert"],[role="status"]'),
  )
    .filter((n) => !n.closest('[data-agent-ignore]'))
    .map((n) => clean(n.innerText, 200))
    .filter(Boolean);

  return {
    path: window.location.pathname,
    title: document.title,
    routes,
    page_text: clean(content.innerText, 5000),
    notifications,
    elements,
  };
};
