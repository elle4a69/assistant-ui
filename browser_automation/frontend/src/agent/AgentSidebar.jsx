import { useEffect, useState } from "react";
import { AgentOrb } from "./AgentOrb";
import { ChatCard } from "./ChatCard";
import { ActivityWindow } from "./ActivityWindow";

const usePersistedFlag = (key, init) => {
  const [v, setV] = useState(() => { const s = localStorage.getItem(key); return s === null ? init : s === "true"; });
  useEffect(() => { localStorage.setItem(key, String(v)); }, [key, v]);
  return [v, setV];
};

const useNarrow = () => {
  const [n, setN] = useState(() => window.innerWidth < 640);
  useEffect(() => { const f = () => setN(window.innerWidth < 640); window.addEventListener("resize", f); return () => window.removeEventListener("resize", f); }, []);
  return n;
};

export const AgentSidebar = () => {
  const [open, setOpen] = usePersistedFlag("agent_card_open", false);
  const [activity, setActivity] = usePersistedFlag("agent_activity_open", false);
  const narrow = useNarrow();
  return (
    <>
      {open && <ChatCard onClose={() => setOpen(false)} activityOpen={activity} onActivity={() => setActivity(!activity)} inlineLog={narrow && activity} />}
      {activity && !(narrow && open) && <ActivityWindow onClose={() => setActivity(false)} />}
      <AgentOrb small={narrow} onDouble={() => setOpen(!open)} />
    </>
  );
};
