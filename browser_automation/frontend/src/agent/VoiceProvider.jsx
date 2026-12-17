import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import axios from "axios";
import { useAgent } from "./AgentProvider";
import { startOpenAILive } from "./voice/openaiLive";
import { startGrok } from "./voice/grokVoice";
import { startWakeListener, wakeSupported } from "./wakeWord";

const API = `${process.env.REACT_APP_BACKEND_URL}/api`;
export const VOICE_PROVIDERS = [
  { id: "openai", label: "GPT-Live", start: startOpenAILive, keyName: "OPENAI_API_KEY",
    voices: ["marin", "cedar", "quartz", "ripple", "vesper", "willow", "stone", "gleam", "meridian", "bossa", "tempo", "beacon", "delta", "cinder"] },
  { id: "xai", label: "Grok Voice", start: startGrok, keyName: "XAI_API_KEY", voices: ["eve", "ara", "rex", "sal", "leo"] },
];
export const SLEEP_OPTIONS = [0, 30, 60, 120, 300];

const VoiceCtx = createContext(null);
export const useVoice = () => useContext(VoiceCtx);

const load = (k, d) => { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch (e) { return d; } };
const usePersisted = (key, init) => {
  const [v, setV] = useState(() => load(key, init));
  const set = useCallback((x) => { setV(x); localStorage.setItem(key, JSON.stringify(x)); }, [key]);
  return [v, set];
};

export const VoiceProvider = ({ children }) => {
  const { send, busy } = useAgent();
  const [available, setAvailable] = useState({});
  const [provider, setProvider] = usePersisted("voice_provider", "openai");
  const [wakeEnabled, setWakeEnabled] = usePersisted("wake_enabled", false);
  const [wakePhrase, setWakePhrase] = usePersisted("wake_phrase", "Hey Aether");
  const [voices, setVoices] = usePersisted("voice_voices", { openai: "marin", xai: "eve" });
  const [sleepAfter, setSleepAfter] = usePersisted("voice_sleep_after", 60);
  const [idleLeft, setIdleLeft] = useState(null);
  const [notice, setNotice] = useState("");
  const lastActive = useRef(Date.now());
  const touch = useCallback(() => { lastActive.current = Date.now(); }, []);
  const [state, setState] = useState("off");
  const [caption, setCaption] = useState("");
  const [error, setError] = useState("");
  const [wakeListening, setWakeListening] = useState(false);
  const conn = useRef(null);
  const sendRef = useRef(send);
  sendRef.current = send;

  useEffect(() => {
    axios.get(`${API}/voice/providers`).then((r) => {
      setAvailable(r.data);
      if (!r.data[provider]) { const alt = VOICE_PROVIDERS.find((p) => r.data[p.id]); if (alt) setProvider(alt.id); }
    }).catch(() => {});
    return () => conn.current?.stop();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const onDelegate = useCallback(async (text, reply) => {
    if (!text) return reply("I didn't catch a request. Could you repeat that?");
    setCaption("");
    const said = await sendRef.current(text, { source: "voice" });
    reply(said === null ? "I'm still working on the previous request." : said || "Done.");
  }, []);

  const start = useCallback(async ({ greet = false } = {}) => {
    if (conn.current) return;
    setError("");
    setNotice("");
    setState("connecting");
    touch();
    try {
      const p = VOICE_PROVIDERS.find((x) => x.id === provider);
      conn.current = await p.start({
        api: API, greet, voice: voices[provider], onDelegate, onError: setError,
        onCaption: (c) => { touch(); setCaption(c); },
        onStatus: (st) => { touch(); setState(st); },
        onEnd: () => { conn.current = null; setState("off"); setCaption(""); },
      });
    } catch (e) {
      conn.current = null;
      setError(e.response?.data?.detail || e.message);
      setState("off");
    }
  }, [provider, voices, onDelegate, touch]);

  const stop = useCallback(() => conn.current?.stop(), []);
  const toggle = useCallback(() => (conn.current ? stop() : start()), [start, stop]);

  useEffect(() => {
    if (!wakeEnabled || state !== "off" || !available[provider] || !wakeSupported()) { setWakeListening(false); return undefined; }
    const stopWake = startWakeListener(wakePhrase, () => start({ greet: true }), (m) => { setError(m); setWakeEnabled(false); });
    setWakeListening(true);
    return () => { stopWake(); setWakeListening(false); };
  }, [wakeEnabled, wakePhrase, state, provider, available, start, setWakeEnabled]);

  useEffect(() => { if (busy) touch(); }, [busy, touch]);
  useEffect(() => {
    if (state === "off" || state === "connecting" || !sleepAfter) { setIdleLeft(null); return undefined; }
    const t = setInterval(() => {
      if (busy) touch();
      const left = Math.ceil(sleepAfter - (Date.now() - lastActive.current) / 1000);
      setIdleLeft(left);
      if (left <= 0) {
        clearInterval(t);
        conn.current?.stop();
        setNotice(wakeEnabled ? `Voice went to sleep. Say “${wakePhrase}” to wake it.` : "Voice went to sleep after inactivity.");
      }
    }, 1000);
    return () => clearInterval(t);
  }, [state, sleepAfter, busy, touch, wakeEnabled, wakePhrase]);

  const value = {
    voices, setVoice: (id, voice) => setVoices({ ...voices, [id]: voice }), sleepAfter, setSleepAfter, idleLeft, notice,
    available, provider, setProvider, state, caption, error, start, stop, toggle, active: state !== "off",
    wakeEnabled, setWakeEnabled, wakePhrase, setWakePhrase, wakeListening, wakeSupported: wakeSupported(),
    providerLabel: VOICE_PROVIDERS.find((p) => p.id === provider)?.label,
  };
  return <VoiceCtx.Provider value={value}>{children}</VoiceCtx.Provider>;
};
