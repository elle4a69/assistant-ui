import axios from "axios";

const toB64 = (u8) => { let s = ""; for (let i = 0; i < u8.length; i++) s += String.fromCharCode(u8[i]); return btoa(s); };
const pcm16 = (f) => {
  const out = new Int16Array(f.length);
  for (let i = 0; i < f.length; i++) { const x = Math.max(-1, Math.min(1, f[i])); out[i] = x < 0 ? x * 32768 : x * 32767; }
  return new Uint8Array(out.buffer);
};

const TOOL = {
  type: "function",
  name: "operate_app",
  description: "Hand a request to the UI agent that navigates pages, fills forms, clicks and reads data in this app. Returns what the agent did or wants to ask.",
  parameters: { type: "object", properties: { request: { type: "string", description: "The user's request including every detail they provided" } }, required: ["request"] },
};

// Grok Voice: speech-to-speech over WebSocket, one tool that delegates to our UI agent.
export const startGrok = async ({ api, greet, voice = "eve", onStatus, onCaption, onDelegate, onError, onEnd }) => {
  const { data } = await axios.post(`${api}/voice/xai/token`);
  const ctx = new AudioContext();
  const mic = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } });
  const ws = new WebSocket(`wss://api.x.ai/v1/realtime?model=${data.model}`, [`xai-client-secret.${data.token}`]);
  const send = (x) => ws.readyState === WebSocket.OPEN && ws.send(JSON.stringify(x));
  const sources = new Set();
  let nextAt = 0;
  let ended = false;

  const play = (b64) => {
    const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
    const pcm = new Int16Array(bytes.buffer);
    const buf = ctx.createBuffer(1, pcm.length, 24000);
    const ch = buf.getChannelData(0);
    for (let i = 0; i < pcm.length; i++) ch[i] = pcm[i] / 32768;
    const node = ctx.createBufferSource();
    node.buffer = buf;
    node.connect(ctx.destination);
    nextAt = Math.max(nextAt, ctx.currentTime);
    node.start(nextAt);
    nextAt += buf.duration;
    sources.add(node);
    node.onended = () => sources.delete(node);
  };
  const stopPlayback = () => { sources.forEach((s) => { try { s.stop(); } catch (e) { /* already stopped */ } }); sources.clear(); nextAt = 0; };

  const input = ctx.createMediaStreamSource(mic);
  const proc = ctx.createScriptProcessor(4096, 1, 1);
  const mute = ctx.createGain();
  mute.gain.value = 0;
  proc.onaudioprocess = (e) => send({ type: "input_audio_buffer.append", audio: toB64(pcm16(e.inputBuffer.getChannelData(0))) });
  input.connect(proc);
  proc.connect(mute);
  mute.connect(ctx.destination);

  const cleanup = () => {
    if (ended) return;
    ended = true;
    stopPlayback();
    proc.disconnect();
    mic.getTracks().forEach((t) => t.stop());
    if (ws.readyState <= WebSocket.OPEN) ws.close();
    ctx.close();
    onEnd();
  };

  ws.onopen = () => {
    onStatus("listening");
    send({
      type: "session.update",
      session: {
        voice,
        instructions: `${data.instructions} Always call operate_app for any app-related request, then speak its result.`,
        turn_detection: { type: "server_vad" },
        audio: {
          input: { format: { type: "audio/pcm", rate: ctx.sampleRate }, transcription: { model: "grok-transcribe" } },
          output: { format: { type: "audio/pcm", rate: 24000 } },
        },
        tools: [TOOL],
      },
    });
    if (greet) {
      send({ type: "conversation.item.create", item: { type: "message", role: "user", content: [{ type: "input_text", text: "(I just said the wake word. Greet me in a few words.)" }] } });
      send({ type: "response.create" });
    }
  };
  ws.onmessage = (e) => {
    const ev = JSON.parse(e.data);
    if (ev.type === "response.output_audio.delta") { onStatus("speaking"); play(ev.delta); }
    else if (ev.type === "input_audio_buffer.speech_started") { stopPlayback(); onStatus("listening"); }
    else if (ev.type?.startsWith("conversation.item.input_audio_transcription")) { const t = ev.transcript ?? ev.text; if (t) onCaption(t); }
    else if (ev.type === "response.function_call_arguments.done") {
      let args = {};
      try { args = JSON.parse(ev.arguments || "{}"); } catch (err) { args = {}; }
      onDelegate(args.request || "", (content) => {
        send({ type: "conversation.item.create", item: { type: "function_call_output", call_id: ev.call_id, output: JSON.stringify({ result: content }) } });
        send({ type: "response.create" });
      });
    } else if (ev.type === "error") onError(ev.error?.message || "Grok voice error");
  };
  ws.onerror = () => onError("Grok voice connection error");
  ws.onclose = cleanup;

  return { stop: cleanup };
};
