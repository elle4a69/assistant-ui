import { Link } from "react-router-dom";
import { motion } from "framer-motion";
import { MousePointer2, Keyboard, Route, ScanText, ArrowRight } from "lucide-react";

const FEATURES = [
  { icon: Route, title: "Navigates pages", text: "Moves between routes just like a user would." },
  { icon: Keyboard, title: "Types live", text: "Fills every field character by character, in view." },
  { icon: MousePointer2, title: "Clicks anything", text: "Buttons, radios, checkboxes, selects and links." },
  { icon: ScanText, title: "Reads the screen", text: "Extracts data from any page to answer questions." },
];

export default function Home() {
  return (
    <div className="space-y-16">
      <motion.section initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }} className="max-w-3xl space-y-6 pt-6">
        <p className="font-mono text-xs uppercase tracking-[0.25em] text-cyan-400/90">agent ui plugin · v1</p>
        <h1 className="font-display text-4xl font-extrabold leading-[1.05] tracking-tight text-slate-50 sm:text-5xl lg:text-6xl">
          An AI agent that drives <span className="text-cyan-400">your actual UI.</span>
        </h1>
        <p className="max-w-xl text-base text-slate-400">
          Chat with the agent on the right. It discusses the details with you, then navigates, fills forms and reads data — every move visible on screen.
        </p>
        <div className="flex gap-3">
          <Link to="/onboarding" data-testid="home-cta-onboarding" className="inline-flex items-center gap-2 rounded-md bg-indigo-500 px-5 py-2.5 text-sm font-semibold text-white transition-colors hover:bg-indigo-400">
            Open onboarding <ArrowRight className="h-4 w-4" />
          </Link>
          <Link to="/records" data-testid="home-cta-records" className="rounded-md border border-white/10 px-5 py-2.5 text-sm text-slate-300 transition-colors hover:border-white/25 hover:text-white">
            View records
          </Link>
        </div>
      </motion.section>
      <section className="grid gap-4 sm:grid-cols-2">
        {FEATURES.map((f, i) => (
          <motion.div key={f.title} initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.1 + i * 0.07 }}
            data-testid={`feature-card-${i}`} className="rounded-xl border border-white/[0.07] bg-[#0F172A]/70 p-6 transition-colors hover:border-indigo-400/30">
            <f.icon className="mb-4 h-5 w-5 text-cyan-400" />
            <h3 className="font-display text-lg font-semibold text-slate-100">{f.title}</h3>
            <p className="mt-1 text-sm text-slate-400">{f.text}</p>
          </motion.div>
        ))}
      </section>
    </div>
  );
}
