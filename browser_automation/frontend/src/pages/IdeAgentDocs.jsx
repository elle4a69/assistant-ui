import { useEffect, useState } from "react";
import { Copy, Check, ExternalLink, Download } from "lucide-react";
import { toast } from "sonner";

const DOCS = `${process.env.REACT_APP_BACKEND_URL}/api/tools/docs`;
const PY_FETCH = `curl -o aether_browser.py "${process.env.REACT_APP_BACKEND_URL}/api/tools/python?api=${process.env.REACT_APP_BACKEND_URL}"`;

const extractPrompt = (md) => (md.split("## 10.")[1] || "").split("```")[1]?.trim() || "";

export const IdeAgentDocs = () => {
  const [md, setMd] = useState("");
  const [copied, setCopied] = useState("");
  useEffect(() => { fetch(DOCS).then((r) => r.text()).then(setMd).catch(() => setMd("")); }, []);
  const prompt = extractPrompt(md);
  const copy = async (key, text) => {
    await navigator.clipboard.writeText(text);
    setCopied(key); toast.success("Copied"); setTimeout(() => setCopied(""), 1500);
  };
  const btn = "inline-flex items-center gap-1.5 rounded-md border border-white/10 px-3 py-1.5 text-xs text-slate-200 transition-colors hover:border-cyan-400/50 hover:text-cyan-200";
  return (
    <div className="mt-4 space-y-3">
      <div className="flex flex-wrap gap-2">
        <a data-testid="ide-docs-open" href={DOCS} target="_blank" rel="noreferrer" className={btn}><ExternalLink className="h-3.5 w-3.5" />Open full guide</a>
        <a data-testid="ide-docs-download" href={`data:text/markdown;charset=utf-8,${encodeURIComponent(md)}`} download="AETHER_TOOLS_API.md" className={btn}><Download className="h-3.5 w-3.5" />Download .md</a>
        <button data-testid="ide-docs-copy-all" disabled={!md} onClick={() => copy("all", md)} className={btn}>{copied === "all" ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}Copy full guide</button>
      </div>
      <p className="text-xs text-slate-400">Python helper. Have your IDE agent fetch it into your project (plain Python, no installs):</p>
      <div className="relative">
        <pre data-testid="ide-python-fetch" className="overflow-auto rounded-lg border border-white/[0.07] bg-black/40 p-3 pr-20 font-mono text-[11px] text-cyan-100/90">{PY_FETCH}</pre>
        <button data-testid="ide-python-copy" onClick={() => copy("py", PY_FETCH)} className={`${btn} absolute right-2 top-1.5 bg-[#0F172A]`}>{copied === "py" ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}Copy</button>
      </div>
      <p className="text-xs text-slate-400">Paste this into your IDE agent's rules or instructions (Cursor rules, CLAUDE.md, Copilot instructions...):</p>
      <div className="relative">
        <pre data-testid="ide-docs-prompt" className="max-h-72 overflow-auto rounded-lg border border-white/[0.07] bg-black/40 p-4 font-mono text-[11px] leading-relaxed text-cyan-100/90 whitespace-pre-wrap">{prompt || "Loading…"}</pre>
        <button data-testid="ide-docs-copy-prompt" disabled={!prompt} onClick={() => copy("prompt", prompt)} className={`${btn} absolute right-2 top-2 bg-[#0F172A]`}>{copied === "prompt" ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}Copy</button>
      </div>
    </div>
  );
};
