const waitIce = (pc) => new Promise((resolve) => {
  if (pc.iceGatheringState === "complete") return resolve();
  const t = setTimeout(resolve, 3000);
  pc.addEventListener("icegatheringstatechange", () => {
    if (pc.iceGatheringState === "complete") { clearTimeout(t); resolve(); }
  });
});

// GPT-Live (client delegation): GPT-Live talks, our UI agent does the work.
export const startOpenAILive = async ({ api, greet, voice, onStatus, onCaption, onDelegate, onError, onEnd }) => {
  const pc = new RTCPeerConnection();
  const audio = new Audio();
  audio.autoplay = true;
  pc.ontrack = (e) => { audio.srcObject = new MediaStream([e.track]); audio.play().catch(() => {}); };
  const mic = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
  mic.getAudioTracks().forEach((t) => pc.addTrack(t, mic));
  const dc = pc.createDataChannel("oai-events");
  const send = (ev) => dc.readyState === "open" && dc.send(JSON.stringify(ev));
  let heard = "";
  let ended = false;

  const cleanup = () => {
    if (ended) return;
    ended = true;
    mic.getTracks().forEach((t) => t.stop());
    dc.close();
    pc.close();
    audio.srcObject = null;
    onEnd();
  };

  dc.onmessage = ({ data }) => {
    const ev = JSON.parse(data);
    if (ev.type === "session.started") {
      onStatus("listening");
      if (greet) send({ type: "session.instructions.append", event_id: "wake_greet", delegation_id: null, content: "The user just said the wake word. Greet them in a few words, like 'Hi, how can I help?'" });
    }
    else if (ev.type === "session.input_transcript.delta") { heard += ev.delta; onCaption(heard); onStatus("listening"); }
    else if (ev.type === "session.output_transcript.delta") onStatus("speaking");
    else if (ev.type === "session.delegation.created") {
      const id = ev.delegation.id;
      setTimeout(() => {
        const text = heard.trim();
        heard = "";
        onDelegate(text, (content) => send({ type: "session.commentary.append", event_id: `res_${Date.now()}`, delegation_id: id, content: content.slice(0, 1800) }));
      }, 600);
    } else if (ev.type === "session.closed") cleanup();
    else if (ev.type === "error" || ev.type === "session.error") onError(ev.error?.message || "GPT-Live error");
  };
  dc.onclose = cleanup;

  const offer = await pc.createOffer();
  await pc.setLocalDescription(offer);
  await waitIce(pc);
  const res = await fetch(`${api}/voice/openai/session`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ sdp: pc.localDescription.sdp, voice }),
  });
  if (!res.ok) { cleanup(); throw new Error((await res.json().catch(() => ({}))).detail || "GPT-Live session failed"); }
  const result = await res.json();
  await pc.setRemoteDescription({ type: "answer", sdp: result.transport.sdp });

  return {
    stop: () => { if (!send({ type: "session.close" })) cleanup(); setTimeout(cleanup, 4000); },
  };
};
