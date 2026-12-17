importScripts("config.js", "runner.js");

chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});

const startFromApp = async (msg) => {
  const { api } = await chrome.storage.local.get("api");
  const API = (api || DEFAULT_API).replace(/\/$/, "");
  const url = /^https?:\/\//i.test(msg.start_url || "") ? msg.start_url : `https://${msg.start_url}`;
  const kind = msg.mode === "case-search" ? "case_search" : "agent";
  const limit = Math.max(1, Math.min(Number(msg.limit) || 20, 500));
  const { run_id: runId } = await AetherRunner.post(API, "/ext/runs", {
    task: kind === "case_search" ? `Case search: top ${limit} results` : msg.task, start_url: url, name: msg.name,
    automation_id: msg.automation_id || null, kind, limit: kind === "case_search" ? limit : null,
  });
  const win = await chrome.windows.create({ url, focused: true, width: 1280, height: 860 });
  const tabId = win.tabs[0].id;
  const capture = async () => {
    try {
      const image = await chrome.tabs.captureVisibleTab(win.id, { format: "jpeg", quality: 50 });
      await fetch(`${API}/api/ext/runs/${runId}/frame`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ image }) });
    } catch (e) { /* window busy or closed */ }
  };
  (async () => {
    const timer = setInterval(capture, 1200);
    try {
      await AetherRunner.waitLoaded(tabId);
      if (kind === "case_search") await AetherRunner.caseSearch({ api: API, tabId, runId, limit });
      else await AetherRunner.run({ api: API, tabId, task: msg.task, runId, hooks: { confirm: AetherRunner.remoteConfirm(API) } });
    } finally {
      clearInterval(timer);
      await capture();
    }
  })();
  return runId;
};

chrome.runtime.onMessage.addListener((msg, _sender, reply) => {
  if (msg?.type === "remote-setting") { pollLoop(); return undefined; }
  if (msg?.type !== "start-run") return undefined;
  startFromApp(msg).then((runId) => reply({ ok: true, run_id: runId })).catch((e) => reply({ ok: false, error: e.message }));
  return true;
});

// ---------- Outside agents (local tools API) control this browser ----------
let lastTab = null;
let polling = false;

const pickTab = async (tabId) => {
  if (tabId) return tabId;
  if (lastTab) { try { await chrome.tabs.get(lastTab); return lastTab; } catch (e) { lastTab = null; } }
  const [t] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  if (!t) throw new Error("No tab available");
  return t.id;
};
const snap = (tabId) => AetherRunner.inTab(tabId, () => window.__aetherAgent.scan(15000));

const COMMANDS = {
  tabs: async () => (await chrome.tabs.query({})).map((t) => ({ tab_id: t.id, url: t.url, title: t.title, active: t.active, window_id: t.windowId })),
  open: async ({ url }) => {
    const t = await chrome.tabs.create({ url, active: true });
    lastTab = t.id;
    await AetherRunner.waitLoaded(t.id);
    return { tab_id: t.id, snapshot: await snap(t.id) };
  },
  snapshot: async ({ tab_id }) => { const id = await pickTab(tab_id); return { tab_id: id, ...(await snap(id)) }; },
  act: async ({ tab_id, action }) => {
    const id = await pickTab(tab_id);
    lastTab = id;
    const r = await AetherRunner.runAction(id, action);
    return { tab_id: id, ...r, snapshot: await snap(id) };
  },
  screenshot: async ({ tab_id }) => {
    const id = await pickTab(tab_id);
    const t = await chrome.tabs.get(id);
    await chrome.tabs.update(id, { active: true });
    await chrome.windows.update(t.windowId, { focused: true });
    await AetherRunner.sleep(350);
    return chrome.tabs.captureVisibleTab(t.windowId, { format: "jpeg", quality: 70 });
  },
  close: async ({ tab_id }) => { const id = await pickTab(tab_id); await chrome.tabs.remove(id); if (lastTab === id) lastTab = null; return { closed: id }; },
  case_search: async ({ url, limit }) => ({ run_id: await startFromApp({ mode: "case-search", start_url: url, limit, name: `Top ${limit}: ${url}` }) }),
  discover: async ({ url }) => {
    const t = await chrome.tabs.create({ url, active: true });
    lastTab = t.id;
    await AetherRunner.waitLoaded(t.id);
    await chrome.scripting.executeScript({ target: { tabId: t.id }, files: ["content.js", "discover.js"] });
    const [r] = await chrome.scripting.executeScript({ target: { tabId: t.id }, func: () => window.__aetherDiscover() });
    return r?.result;
  },
};

const pollLoop = async () => {
  if (polling) return;
  polling = true;
  try {
    for (;;) {
      const { api, allowRemote } = await chrome.storage.local.get(["api", "allowRemote"]);
      const API = (api || DEFAULT_API).replace(/\/$/, "");
      if (allowRemote === false || !API) break;
      let cmd;
      try {
        cmd = await fetch(`${API}/api/ext/commands/next?version=${chrome.runtime.getManifest().version}`).then((r) => r.json());
      } catch (e) { await AetherRunner.sleep(5000); continue; }
      if (!cmd?.id) continue;
      let out;
      try { out = { ok: true, result: await COMMANDS[cmd.op](cmd.args || {}) }; } catch (e) { out = { ok: false, error: e.message }; }
      await fetch(`${API}/api/ext/commands/${cmd.id}/result`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(out) }).catch(() => {});
    }
  } finally { polling = false; }
};

chrome.alarms.create("aether-keepalive", { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener(() => pollLoop());
chrome.runtime.onStartup.addListener(() => pollLoop());
pollLoop();
