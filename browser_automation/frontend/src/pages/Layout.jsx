import { NavLink, Outlet } from "react-router-dom";
import { Cpu } from "lucide-react";

const LINKS = [
  { to: "/", label: "Home", id: "nav-home" },
  { to: "/onboarding", label: "Onboarding", id: "nav-onboarding" },
  { to: "/records", label: "Records", id: "nav-records" },
  { to: "/sessions", label: "Replay", id: "nav-replay" },
  { to: "/automations", label: "Automate", id: "nav-automations" },
  { to: "/cases", label: "Cases", id: "nav-cases" },
  { to: "/templates", label: "Templates", id: "nav-templates" },
  { to: "/qa-sentinel", label: "QA", id: "nav-qa-sentinel" },
  { to: "/guide", label: "Guide", id: "nav-guide" },
];

export default function Layout() {
  return (
    <div className="min-h-screen bg-[#070A11] pr-0 text-slate-200 lg:pr-[var(--agent-w)]">
      <nav className="sticky top-0 z-40 border-b border-white/5 bg-[#070A11]/80 backdrop-blur-xl">
        <div className="mx-auto flex max-w-5xl items-center gap-4 px-4 py-4 sm:gap-8 sm:px-6">
          <div className="flex items-center gap-2 font-display font-extrabold tracking-tight text-slate-50">
            <Cpu className="h-5 w-5 text-cyan-400" /> Aether
          </div>
          <div className="-mr-4 flex gap-1 overflow-x-auto pr-8 [mask-image:linear-gradient(to_right,black_80%,transparent)] sm:mr-0 sm:pr-0 sm:[mask-image:none]">
            {LINKS.map((l) => (
              <NavLink key={l.to} to={l.to} end data-testid={l.id}
                className={({ isActive }) => `shrink-0 rounded-md px-2.5 py-1.5 text-sm sm:px-3 transition-colors ${isActive ? "bg-white/5 text-slate-50" : "text-slate-400 hover:text-slate-100"}`}>
                {l.label}
              </NavLink>
            ))}
          </div>
        </div>
      </nav>
      <main className="mx-auto max-w-5xl px-4 pb-32 pt-10 sm:px-6 md:py-12">
        <Outlet />
      </main>
    </div>
  );
}
