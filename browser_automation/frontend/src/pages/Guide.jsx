import { IdeAgentDocs } from "./IdeAgentDocs";

const BASE = process.env.REACT_APP_BACKEND_URL;

const SECTIONS = [
  { id: "pilot", title: "Pilot: the on-page agent", items: [
    "The round orb (bottom-right) is the agent. Single click turns hands-free voice on or off. Double-click opens the chat card. Drag the orb anywhere.",
    "Orb colours: indigo = ready, cyan = listening, pink = speaking, amber = working on the page, dark cyan dot = waiting for the wake word, grey = voice not connected, red = error.",
    "Chat card: drag it by its header and resize it from the top-left corner. Header buttons: Activity (opens a separate window with every action), New session, Settings, Close.",
    "Everything the agent does is visible: a glowing cursor moves to each element, highlights it and types live." ] },
  { id: "voice", title: "Voice, wake word and auto sleep", items: [
    "Settings → Voice model: GPT-Live or Grok Voice, plus the speaking voice.",
    "Settings → Wake word: say the phrase (default “Hey Aether”) to start voice without touching anything (Chrome, Edge or Safari).",
    "Settings → Auto sleep: voice ends after the chosen silence and goes back to listening for the wake word. The orb label counts down the last 10 seconds." ] },
  { id: "replay", title: "Session Replay", items: ["Replay page: step through any past agent session, see what was filled at each step, or re-enact it on screen (clicks and submits are skipped)."] },
  { id: "auto", title: "Web Automations", items: [
    "Automate page: give a start website and a task. Run in cloud uses a server browser with a live view. Run in my browser uses your Chrome through the extension.",
    "Risky actions (submit, order, pay, delete, send…) pause and wait for Approve or Deny.",
    "Extracted data appears as tables with CSV download. Save automations to rerun them with one click. To act as your logged-in self in the cloud browser, paste your cookies." ] },
  { id: "ext", title: "Chrome extension (Aether Pilot)", items: [
    "Download it on the Automate or Cases page, unzip it, open chrome://extensions, turn on Developer mode, click Load unpacked and pick the aether-pilot folder. Re-download and reload it after updates.",
    "It works on sites that block cloud browsers (e.g. AustLII) because it uses your own connection and logins.",
    "Side panel: click the extension icon to run tasks on the current tab. Its settings hold the server address and the “Allow outside agents” switch." ] },
  { id: "cases", title: "Case Search", items: [
    "Cases page: paste a results or case-list URL and choose how many results (20, 50, 100 or a custom number). It follows “next” pages, opens every case and builds one combined JSON.",
    "Each case includes its title, citation(s), header fields, meta tags, every titled section with numbered paragraphs, markdown with inline links, and every link (made absolute, internal or external flagged)." ] },
  { id: "templates", title: "Templates (field discovery)", items: [
    "Templates page: enter a page URL and click Discover fields. It deep-scans every form control (hidden sections, shadow DOM, same-origin frames) with label, type, options, rules, section and selector.",
    "Edit labels and keys, untick fields you don't need, set default values, then save or export as JSON. Scan with My browser for pages behind a login." ] },
  { id: "api", title: "Tools API for outside agents (IDE agents, scripts)", extra: <IdeAgentDocs />, items: [
    `No key needed (intended for local use). Live endpoint list: GET ${BASE}/api/tools. Full guide for agents: GET ${BASE}/api/tools/docs`,
    "Pick a browser: your Chrome (extension) for logins and bot-protected sites, the cloud browser for quick public pages. Check GET /api/tools/ext/status first.",
    "The loop: open → read snapshot.elements → act with one action on an element ref → use the new snapshot returned (refs change after every action).",
    "Cloud browser: POST /api/tools/browser/open {url} → session_id + snapshot; POST /api/tools/browser/{id}/act {action}; GET …/snapshot, …/screenshot; DELETE /api/tools/browser/{id}.",
    "Your Chrome (extension, “Allow outside agents” on): GET /api/tools/ext/status, /tabs, /snapshot?tab_id=, /screenshot?tab_id=; POST /api/tools/ext/open {url}, /act {tab_id, action}, /close, /case-search {url, limit}.",
    "Templates: POST /api/templates/discover {url, via: cloud|extension}; GET/POST /api/templates. Whole AI tasks: POST /api/automation-runs {start_url, task}.",
    "Actions: navigate{url} · back · click{ref} · type{ref,text,submit} · select{ref,value} · check{ref,checked} · press{key} · scroll{direction|ref} · wait{ms}. The refs come from the snapshot's elements list.",
    "Extension commands run one at a time, so send them in order and not in parallel. Errors: 503 means the extension isn't connected, 424 means the page or Chrome didn't answer in time, 429 means too many cloud sessions." ] },
];

export default function Guide() {
  return (
    <div className="space-y-8">
      <div>
        <p className="font-mono text-xs uppercase tracking-[0.25em] text-cyan-400/90">documentation</p>
        <h1 className="mt-2 font-display text-4xl font-extrabold tracking-tight text-slate-50">Guide</h1>
        <nav className="mt-4 flex flex-wrap gap-2">{SECTIONS.map((s) => <a key={s.id} href={`#${s.id}`} data-testid={`guide-link-${s.id}`} className="rounded-full border border-white/10 px-3 py-1 text-xs text-slate-300 hover:border-cyan-400/50">{s.title}</a>)}</nav>
      </div>
      {SECTIONS.map((s) => (
        <section key={s.id} id={s.id} data-testid={`guide-section-${s.id}`} className="scroll-mt-20 rounded-xl border border-white/[0.07] bg-[#0F172A]/60 p-6">
          <h2 className="font-display text-lg font-semibold text-slate-50">{s.title}</h2>
          <ul className="mt-3 list-disc space-y-2 pl-5 text-sm leading-relaxed text-slate-300">{s.items.map((i) => <li key={i}>{i}</li>)}</ul>
          {s.extra}
        </section>
      ))}
    </div>
  );
}
