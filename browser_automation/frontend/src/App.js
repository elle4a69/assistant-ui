import "@/App.css";
import { BrowserRouter, Routes, Route } from "react-router-dom";
import { Toaster } from "sonner";
import { AgentProvider, AgentSidebar } from "@/agent";
import Layout from "@/pages/Layout";
import Home from "@/pages/Home";
import Onboarding from "@/pages/Onboarding";
import Records from "@/pages/Records";
import Replay from "@/pages/Replay";
import Automations from "@/pages/Automations";
import CaseSearch from "@/pages/CaseSearch";
import Templates from "@/pages/Templates";
import Guide from "@/pages/Guide";
import QASentinel from "@/pages/QASentinel";

const ROUTES = [
  { path: "/", description: "Home / overview" },
  { path: "/onboarding", description: "Client onboarding form (create a new client)" },
  { path: "/records", description: "List of onboarded clients: search, view details, delete" },
  { path: "/sessions", description: "Replay past agent sessions step by step" },
  { path: "/automations", description: "Web automations: run the agent in a cloud browser on any website to extract data or do tasks" },
  { path: "/cases", description: "Case Search: paste a case results URL and number of results; collects every case into a structured JSON via the Chrome extension" },
  { path: "/templates", description: "Templates: discover all fields on a website page, edit and save them as a template" },
  { path: "/guide", description: "Guide / documentation of every feature and the Tools API" },
  { path: "/qa-sentinel", description: "QA Sentinel: UI workflow validation with browser evidence" },
];

const SUGGESTIONS = [
  "Help me onboard a new client — ask me the questions",
  "Fill the onboarding form with realistic demo data and submit it",
  "Go to records and summarize our clients",
];

function App() {
  return (
    <BrowserRouter>
      <AgentProvider routes={ROUTES}>
        <Routes>
          <Route element={<Layout />}>
            <Route path="/" element={<Home />} />
            <Route path="/onboarding" element={<Onboarding />} />
            <Route path="/records" element={<Records />} />
            <Route path="/sessions" element={<Replay />} />
            <Route path="/automations" element={<Automations />} />
            <Route path="/cases" element={<CaseSearch />} />
            <Route path="/templates" element={<Templates />} />
            <Route path="/guide" element={<Guide />} />
            <Route path="/qa-sentinel" element={<QASentinel />} />
          </Route>
        </Routes>
        <AgentSidebar suggestions={SUGGESTIONS} />
        <Toaster theme="dark" position="bottom-left" />
      </AgentProvider>
    </BrowserRouter>
  );
}

export default App;
