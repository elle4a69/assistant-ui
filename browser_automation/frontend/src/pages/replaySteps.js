const pretty = (ref = "") => ref.replace(/^(input|select|textarea|checkbox|radio|datepicker|button)-/, "").replace(/-/g, " ");

export const buildSteps = (timeline) => {
  const steps = [];
  let pending = [];
  const attach = (results = []) => {
    pending.forEach((s, k) => {
      const r = results[k];
      if (r) Object.assign(s, { ok: r.ok, label: r.label, error: r.error, result: r.result });
    });
    pending = [];
  };
  for (const m of timeline) {
    if (m.kind === "user") { attach(); steps.push({ kind: "user", text: m.text, path: m.path, at: m.created_at }); }
    else if (m.kind === "observation" || m.kind === "final") attach(m.results || []);
    else if (m.kind === "assistant") {
      attach();
      if (m.text) steps.push({ kind: "say", text: m.text, path: m.path, at: m.created_at });
      (m.actions || []).forEach((a) => {
        const s = { kind: "action", action: a, path: m.path, at: m.created_at };
        steps.push(s);
        pending.push(s);
      });
    }
  }
  return steps;
};

export const describeStep = (s) => {
  if (s.kind === "user") return `User: ${s.text}`;
  if (s.kind === "say") return `Agent: ${s.text}`;
  const a = s.action;
  const field = s.label || pretty(a.ref);
  switch (a.type) {
    case "navigate": return `Navigated to ${a.path}`;
    case "type": return `Typed "${a.text}" into ${field}`;
    case "select": return `Selected "${a.value}" in ${field}`;
    case "pick_date": return `Picked ${a.date} in ${field}`;
    case "check": return `${a.checked === false ? "Unchecked" : "Checked"} ${field}`;
    case "click": return `Clicked ${field}`;
    case "scroll": return `Scrolled to ${field}`;
    default: return `${a.type} ${a.ref || ""}`;
  }
};

export const filledValues = (steps) => {
  const out = {};
  for (const s of steps) {
    if (s.kind !== "action" || s.ok === false) continue;
    const a = s.action;
    const field = s.label || pretty(a.ref);
    if (a.type === "type") out[field] = a.text;
    else if (a.type === "select") out[field] = a.value;
    else if (a.type === "pick_date") out[field] = a.date;
    else if (a.type === "check") out[field] = a.checked === false ? "No" : "Yes";
  }
  return out;
};
