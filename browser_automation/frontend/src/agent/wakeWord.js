const norm = (s) => s.toLowerCase().replace(/[^a-z0-9 ]/g, " ").replace(/\s+/g, " ").trim();
// consonant skeleton so "hey aether" also matches "hey ether" / "hey either"
const skeleton = (s) => norm(s).split(" ").map((w) => w[0] + w.slice(1).replace(/[aeiouy]/g, "")).join(" ");

export const wakeSupported = () => !!(window.SpeechRecognition || window.webkitSpeechRecognition);

export const startWakeListener = (phrase, onWake, onError) => {
  const R = window.SpeechRecognition || window.webkitSpeechRecognition;
  const rec = new R();
  rec.continuous = true;
  rec.interimResults = true;
  rec.lang = "en-US";
  const target = norm(phrase);
  const targetSk = skeleton(phrase).replace(/^[aeiouy]/, "");
  let active = true;

  rec.onresult = (e) => {
    for (let i = e.resultIndex; i < e.results.length; i++) {
      const heard = e.results[i][0].transcript;
      if (norm(heard).includes(target) || skeleton(heard).includes(targetSk)) {
        active = false;
        rec.abort();
        onWake();
        return;
      }
    }
  };
  rec.onerror = (e) => {
    if (e.error === "not-allowed" || e.error === "service-not-allowed") {
      active = false;
      onError("Microphone permission is needed for the wake word");
    }
  };
  rec.onend = () => { if (active) { try { rec.start(); } catch (err) { /* already started */ } } };
  try { rec.start(); } catch (err) { onError(err.message); }
  return () => { active = false; rec.abort(); };
};
