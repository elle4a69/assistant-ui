import { findByRef, labelFor } from "./scanner";

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const protoFor = (el) =>
  el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype
    : el.tagName === "SELECT" ? HTMLSelectElement.prototype
    : HTMLInputElement.prototype;

const setNativeValue = (el, value) => {
  Object.getOwnPropertyDescriptor(protoFor(el), "value").set.call(el, value);
  el.dispatchEvent(new Event("input", { bubbles: true }));
  el.dispatchEvent(new Event("change", { bubbles: true }));
};

// Full pointer/mouse sequence so headless libs (Radix, etc.) that listen to pointerdown/up react like a real click
export const realClick = (el) => {
  const r = el.getBoundingClientRect();
  const o = { bubbles: true, cancelable: true, composed: true, clientX: r.left + r.width / 2, clientY: r.top + r.height / 2, button: 0, buttons: 1, pointerId: 1, pointerType: "mouse", isPrimary: true, view: window };
  el.dispatchEvent(new PointerEvent("pointermove", o));
  el.dispatchEvent(new PointerEvent("pointerdown", o));
  el.dispatchEvent(new MouseEvent("mousedown", o));
  el.dispatchEvent(new PointerEvent("pointerup", { ...o, buttons: 0 }));
  el.dispatchEvent(new MouseEvent("mouseup", { ...o, buttons: 0 }));
  el.click();
};

const pressEnter = (el) => {
  el.focus();
  ["keydown", "keyup"].forEach((t) => el.dispatchEvent(new KeyboardEvent(t, { key: "Enter", code: "Enter", bubbles: true, cancelable: true })));
};

const norm = (t) => (t || "").replace(/\s+/g, " ").trim().toLowerCase();
const visible = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };

const popupRoot = () =>
  [...document.querySelectorAll('[data-radix-popper-content-wrapper],[role="dialog"],[role="listbox"]')].filter(visible).pop();

const parseCaption = (root) => {
  const node = [...root.querySelectorAll("*")].find((n) => n.children.length === 0 && /^[A-Za-z]+\s+\d{4}$/.test(n.textContent.trim()));
  if (!node) return null;
  const d = new Date(`${node.textContent.trim()} 1`);
  return isNaN(d) ? null : { y: d.getFullYear(), m: d.getMonth() };
};

const navButton = (root, dir) =>
  [...root.querySelectorAll("button")].find((b) => new RegExp(dir, "i").test(`${b.getAttribute("aria-label") || ""} ${b.name || ""}`));

// ui: { point(el, label), clickPulse(), hide(), status(s), speed(), aborted() }
export const createExecutor = ({ ui, navigate }) => {
  const wait = (ms) => sleep(ms * ui.speed());

  const show = async (el, label) => {
    el.scrollIntoView({ block: "center", behavior: "smooth" });
    await wait(300);
    ui.point(el, label);
    await wait(500);
  };

  const target = async (ref, label) => {
    const el = findByRef(ref);
    if (!el) throw new Error(`Element "${ref}" not found`);
    await show(el, label);
    return el;
  };

  const press = async (el) => { ui.clickPulse(); await wait(120); realClick(el); };

  const pickOption = async (value) => {
    const v = norm(value);
    const opts = [...document.querySelectorAll('[role="option"],[role="menuitem"]')].filter(visible);
    const opt = opts.find((o) => norm(o.textContent) === v || norm(o.dataset.value) === v) || opts.find((o) => norm(o.textContent).includes(v));
    if (!opt) throw new Error(`Option "${value}" not found (available: ${opts.map((o) => o.textContent.trim()).join(", ")})`);
    await show(opt, `Choosing "${opt.textContent.trim()}"`);
    await press(opt);
    await wait(250);
    if (opt.isConnected && visible(opt)) pressEnter(opt);
    return opt.textContent.trim();
  };

  const handlers = {
    navigate: async ({ path }) => {
      ui.status("NAVIGATING");
      ui.hide();
      navigate(path);
      await wait(700);
      return `Navigated to ${path}`;
    },
    click: async ({ ref }) => {
      ui.status("CLICKING");
      const el = await target(ref, "Clicking");
      await press(el);
      await wait(400);
      return `Clicked ${ref}`;
    },
    type: async ({ ref, text = "" }) => {
      ui.status("TYPING");
      const el = await target(ref, `Typing "${String(text).slice(0, 24)}"`);
      el.focus();
      if (["date", "time", "number"].includes(el.type)) {
        setNativeValue(el, String(text));
      } else {
        setNativeValue(el, "");
        let cur = "";
        for (const ch of String(text)) {
          if (ui.aborted()) break;
          cur += ch;
          setNativeValue(el, cur);
          await wait(35);
        }
      }
      await wait(150);
      el.blur();
      return `Typed "${text}" into ${ref}`;
    },
    select: async ({ ref, value }) => {
      ui.status("SELECTING");
      const el = await target(ref, `Selecting "${value}"`);
      if (el.tagName === "SELECT") {
        const v = norm(value);
        const opt = [...el.options].find((o) => norm(o.value) === v || norm(o.text) === v) || [...el.options].find((o) => norm(o.text).includes(v));
        if (!opt) throw new Error(`Option "${value}" not found`);
        ui.clickPulse();
        setNativeValue(el, opt.value);
        await wait(300);
        return `Selected "${opt.text}" in ${ref}`;
      }
      if (el.getAttribute("aria-expanded") !== "true") { await press(el); await wait(450); }
      const picked = await pickOption(value);
      await wait(300);
      return `Selected "${picked}" in ${ref}`;
    },
    pick_date: async ({ ref, date }) => {
      ui.status("PICKING DATE");
      const [y, m, d] = String(date).split("-").map(Number);
      if (!y || !m || !d) throw new Error(`Invalid date "${date}", use YYYY-MM-DD`);
      const el = await target(ref, `Picking ${date}`);
      await press(el);
      await wait(450);
      let root = popupRoot();
      if (!root) throw new Error("Calendar did not open");
      for (let i = 0; i < 240; i++) {
        const cap = parseCaption(root);
        if (!cap) throw new Error("Could not read calendar month");
        const diff = y * 12 + (m - 1) - (cap.y * 12 + cap.m);
        if (diff === 0) break;
        const btn = navButton(root, diff > 0 ? "next" : "prev");
        if (!btn) throw new Error("Calendar navigation not found");
        ui.point(btn, diff > 0 ? "Next month" : "Previous month");
        await press(btn);
        await wait(Math.abs(diff) > 3 ? 60 : 250);
        root = popupRoot();
      }
      const day = [...root.querySelectorAll('button[name="day"],[role="gridcell"] button,button[role="gridcell"]')]
        .find((b) => b.textContent.trim() === String(d) && !b.className.includes("outside") && !b.disabled);
      if (!day) throw new Error(`Day ${d} not found`);
      await show(day, `Day ${d}`);
      await press(day);
      await wait(350);
      return `Picked ${date} in ${ref}`;
    },
    check: async ({ ref, checked = true }) => {
      ui.status("CLICKING");
      const el = await target(ref, checked ? "Checking" : "Unchecking");
      const cur = el.checked ?? el.getAttribute("aria-checked") === "true";
      if (cur !== checked) await press(el);
      await wait(300);
      return `${checked ? "Checked" : "Unchecked"} ${ref}`;
    },
    scroll: async ({ ref }) => {
      ui.status("SCROLLING");
      await target(ref, "Scrolling");
      return `Scrolled to ${ref}`;
    },
    wait: async ({ ms = 500 }) => { await sleep(Math.min(ms, 5000)); return `Waited ${ms}ms`; },
  };

  return async (action) => {
    const h = handlers[action.type];
    if (!h) return { action, ok: false, error: `Unknown action ${action.type}` };
    const el = action.ref && findByRef(action.ref);
    const label = el ? labelFor(el) : undefined;
    try {
      return { action, label, ok: true, result: await h(action) };
    } catch (e) {
      return { action, label, ok: false, error: e.message };
    }
  };
};
