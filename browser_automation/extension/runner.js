// Shared agent loop used by the side panel and the background worker.
const AetherRunner = (() => {
  const MAX_STEPS = 30;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  const post = async (api, path, body) => {
    const r = await fetch(`${api}/api${path}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (r.status === 409) throw Object.assign(new Error("Run was stopped"), { stopped: true });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `Server error ${r.status}`);
    return r.json();
  };

  const waitLoaded = async (tabId) => {
    await sleep(400);
    for (let i = 0; i < 60; i++) {
      const t = await chrome.tabs.get(tabId);
      if (t.status === "complete") break;
      await sleep(500);
    }
    await sleep(600);
  };

  const inTab = async (tabId, fn, arg) => {
    await chrome.scripting.executeScript({ target: { tabId }, files: ["content.js"] });
    const [res] = await chrome.scripting.executeScript({ target: { tabId }, func: fn, args: arg === undefined ? [] : [arg] });
    return res?.result;
  };

  const runAction = async (tabId, a) => {
    if (a.type === "navigate") {
      const targetUrl = a.url || a.path || "";
      const validUrl = /^https?:\/\//i.test(targetUrl) ? targetUrl : `https://${targetUrl}`;
      await chrome.tabs.update(tabId, { url: validUrl });
      await waitLoaded(tabId);
      return { ok: true, result: `Opened ${validUrl}` };
    }
    if (a.type === "back") { await chrome.tabs.goBack(tabId); await waitLoaded(tabId); return { ok: true, result: "Went back" }; }
    try {
      const r = await inTab(tabId, (x) => window.__aetherAgent.exec(x), a);
      await waitLoaded(tabId);
      return r || { ok: true, result: `${a.type} done (page changed)` };
    } catch (e) {
      await waitLoaded(tabId);
      return { ok: true, result: `${a.type} done (page navigated)` };
    }
  };

  // hooks: { onSay, onLog, onStatus, onExtract, confirm(action) -> Promise<bool>, isStopped() }
  const run = async ({ api, tabId, task, startUrl, runId, name, hooks }) => {
    const h = { onSay() {}, onLog() {}, onStatus() {}, onExtract() {}, isStopped: () => false, ...hooks };
    const pending = [];
    let serverStop = false;
    const log = (text, ok = true) => { h.onLog(text, ok); pending.push({ text, ok }); };
    const stopped = () => serverStop || h.isStopped();
    if (!runId) ({ run_id: runId } = await post(api, "/ext/runs", { task, start_url: startUrl, name }));
    let status = "done";
    try {
      let observation = null;
      for (let step = 0; step < MAX_STEPS && !stopped(); step++) {
        h.onStatus("thinking");
        const page = await inTab(tabId, () => window.__aetherAgent.scan(15000));
        const res = await post(api, `/ext/runs/${runId}/step`, { observation, page_state: page });
        if (res.say) h.onSay(res.say);
        res.extracted.forEach((m) => log(m));
        h.onStatus("running");
        const results = [];
        for (const a of res.actions) {
          if (stopped()) break;
          if (a.needs_confirmation) {
            h.onStatus("awaiting");
            const ok = await h.confirm(a, runId);
            h.onStatus("running");
            if (stopped() || (!ok && (await fetch(`${api}/api/ext/runs/${runId}/control`).then((r) => r.json()).catch(() => ({}))).stop)) { serverStop = true; break; }
            if (!ok) {
              log(`You declined: ${a.type} ${a.label || ""}`, false);
              results.push({ action: a, ok: false, error: "User declined this action" });
              continue;
            }
          }
          const r = await runAction(tabId, a);
          log(r.ok ? r.result : `${a.type} failed: ${r.error}`, r.ok);
          results.push({ action: a, ...r });
        }
        const lr = await post(api, `/ext/runs/${runId}/log`, { logs: pending.splice(0), url: (await chrome.tabs.get(tabId)).url });
        serverStop = serverStop || lr.stop;
        if (res.extracted.length) h.onExtract(runId);
        if (!res.continue && results.every((r) => r.ok)) break;
        observation = results;
      }
      if (stopped()) status = "stopped";
    } catch (e) {
      status = e.stopped ? "stopped" : "error";
      if (!e.stopped) log(e.message, false);
    } finally {
      inTab(tabId, () => window.__aetherAgent.clear()).catch(() => {});
    }
    await post(api, `/ext/runs/${runId}/log`, { logs: pending.splice(0), status }).catch(() => {});
    h.onStatus(status);
    return { runId, status };
  };

  // Approval handled in the web app: publish pending action, poll for the decision.
  const remoteConfirm = (api) => async (a, runId) => {
    await post(api, `/ext/runs/${runId}/pending`, { action: a });
    for (let i = 0; i < 600; i++) {
      await sleep(1000);
      const c = await fetch(`${api}/api/ext/runs/${runId}/control`).then((r) => r.json()).catch(() => ({}));
      if (c.stop) return false;
      if (c.decision === true || c.decision === false) return c.decision;
    }
    return false;
  };

  // Case search: collect result links (following "next" pages) then extract each case document.
  const caseSearch = async ({ api, tabId, runId, limit }) => {
    const pending = [];
    const flush = async (status) => {
      const r = await post(api, `/ext/runs/${runId}/log`, { logs: pending.splice(0), url: (await chrome.tabs.get(tabId).catch(() => ({}))).url, status }).catch(() => ({}));
      return r.stop;
    };
    const log = (text, ok = true) => pending.push({ text, ok });
    const inject = () => chrome.scripting.executeScript({ target: { tabId }, files: ["content.js", "cases.js"] });
    const call = async (fn, arg) => { await inject(); const [r] = await chrome.scripting.executeScript({ target: { tabId }, func: fn, args: arg === undefined ? [] : [arg] }); return r?.result; };
    const settle = async () => {
      await waitLoaded(tabId);
      for (let i = 0; i < 20; i++) {
        const t = (await chrome.tabs.get(tabId)).title || "";
        if (!/just a moment|not a bot|attention required|verifying/i.test(t)) return;
        await sleep(1000);
      }
    };
    let status = "done";
    try {
      await settle();
      const links = [];
      const seen = new Set();
      for (let page = 1; page <= 25 && links.length < limit; page++) {
        const r = await call(() => window.__aetherCases.resultLinks());
        const fresh = (r?.results || []).filter((x) => !seen.has(x.href));
        fresh.forEach((x) => { seen.add(x.href); links.push(x); });
        log(`Results page ${page}: found ${fresh.length} results (${Math.min(links.length, limit)}/${limit})`);
        if (await flush()) throw Object.assign(new Error("stopped"), { stopped: true });
        if (links.length >= limit || !r?.next || !fresh.length) break;
        await chrome.tabs.update(tabId, { url: r.next });
        await settle();
      }
      const targets = links.slice(0, limit);
      if (!targets.length) throw new Error("No results found on this page. Check the URL shows a list of cases.");
      log(`Collecting ${targets.length} cases…`);
      for (let i = 0; i < targets.length; i++) {
        const t = targets[i];
        try {
          await call((h) => window.__aetherCases.highlight(h), t.href).catch(() => {});
          await sleep(400);
          await chrome.tabs.update(tabId, { url: t.href });
          await settle();
          const c = await call(() => window.__aetherCases.extractCase());
          await post(api, `/ext/runs/${runId}/case`, { case: { ...c, result_title: t.text, result_snippet: t.snippet } });
          log(`(${i + 1}/${targets.length}) ${c.heading || c.title} · ${c.stats.sections} sections, ${c.stats.links} links`);
        } catch (e) {
          if (e.stopped) throw e;
          log(`(${i + 1}/${targets.length}) failed: ${t.text} (${e.message})`, false);
        }
        if (await flush()) throw Object.assign(new Error("stopped"), { stopped: true });
      }
    } catch (e) {
      status = e.stopped ? "stopped" : "error";
      if (!e.stopped) log(e.message, false);
    }
    await flush(status);
    return { runId, status };
  };

  return { run, caseSearch, runAction, post, inTab, waitLoaded, remoteConfirm, sleep };
})();
