import { useCallback, useEffect, useState } from "react";

const read = () => document.documentElement.dataset.aetherExtension || null;

export const useExtension = () => {
  const [version, setVersion] = useState(read);
  useEffect(() => {
    const on = (e) => {
      if (e.source === window && e.data?.source === "aether-ext" && e.data.type === "ready") setVersion(e.data.version);
    };
    window.addEventListener("message", on);
    window.postMessage({ source: "aether-app", type: "ping" }, "*");
    const t = setTimeout(() => setVersion((v) => v || read()), 600);
    return () => { window.removeEventListener("message", on); clearTimeout(t); };
  }, []);

  const startRun = useCallback((payload) => new Promise((resolve, reject) => {
    const reqId = Math.random().toString(36).slice(2);
    const done = () => { window.removeEventListener("message", on); clearTimeout(t); };
    const on = (e) => {
      if (e.source !== window || e.data?.source !== "aether-ext" || e.data.type !== "run-started" || e.data.reqId !== reqId) return;
      done();
      if (e.data.ok) resolve(e.data.run_id);
      else reject(new Error(e.data.error || "The extension could not start the run"));
    };
    const t = setTimeout(() => { done(); reject(new Error("The extension did not respond. Reload it in chrome://extensions and refresh this page.")); }, 15000);
    window.addEventListener("message", on);
    window.postMessage({ source: "aether-app", type: "start-run", reqId, payload }, "*");
  }), []);

  return { installed: !!version, version, startRun };
};
