// Lets the Aether web app start runs in this browser.
(() => {
  const version = chrome.runtime.getManifest().version;
  document.documentElement.dataset.aetherExtension = version;
  window.addEventListener("message", (e) => {
    if (e.source !== window || e.data?.source !== "aether-app") return;
    if (e.data.type === "ping") window.postMessage({ source: "aether-ext", type: "ready", version }, "*");
    if (e.data.type === "start-run") {
      chrome.runtime.sendMessage({ type: "start-run", ...e.data.payload }, (res) => {
        const err = chrome.runtime.lastError;
        window.postMessage({ source: "aether-ext", type: "run-started", reqId: e.data.reqId, ...(res || { ok: false, error: err?.message || "Extension did not respond" }) }, "*");
      });
    }
  });
  window.postMessage({ source: "aether-ext", type: "ready", version }, "*");
})();
