const $ = (id) => document.getElementById(id);
let API = (typeof DEFAULT_API !== "undefined" && DEFAULT_API) ? DEFAULT_API : "http://localhost:8350";

let currentSessionId = localStorage.getItem("aether_active_session") || (`sess_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`);
localStorage.setItem("aether_active_session", currentSessionId);

let isAgentBusy = false;
let chatWs = null;
let reconnectTimer = null;
const seenWsMessageIds = new Set();
let currentAttachment = null; // { path, filename, size, format, summary }

// Load stored API settings
chrome.storage.local.get(["api"]).then(({ api }) => {
  API = (api || (typeof DEFAULT_API !== "undefined" && DEFAULT_API) || "http://localhost:8350").replace(/\/$/, "");
  if ($("apiInput")) $("apiInput").value = API;
  connectWebSocket();
});

if ($("settingsBtn")) {
  $("settingsBtn").onclick = () => {
    $("settings").classList.toggle("hidden");
  };
}

if ($("saveApi")) {
  $("saveApi").onclick = async () => {
    API = $("apiInput").value.trim().replace(/\/$/, "");
    await chrome.storage.local.set({ api: API });
    $("settings").classList.add("hidden");
    connectWebSocket();
  };
}

const esc = (v) => String(v ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

const setStatus = (text, dotClass = "online") => {
  const statusEl = $("sessionStatus");
  const dotEl = $("statusDot");
  if (statusEl) statusEl.textContent = text;
  if (dotEl) {
    dotEl.className = `status-dot ${dotClass}`;
  }
};

const setInputEnabled = (enabled) => {
  const input = $("chatInput");
  const sendBtn = $("sendBtn");
  const attachBtn = $("attachBtn");
  if (input) input.disabled = !enabled;
  if (sendBtn) sendBtn.disabled = !enabled;
  if (attachBtn) attachBtn.disabled = !enabled;
  if (enabled && input) input.focus();
};

const removeWelcome = () => {
  const container = $("chatMessages");
  if (!container) return;
  const welcome = container.querySelector(".chat-welcome");
  if (welcome) welcome.remove();
};

const scrollToBottom = () => {
  const container = $("chatMessages");
  if (container) {
    container.scrollTop = container.scrollHeight;
  }
};

// ---------- Attachment Handling ----------
const attachBtn = $("attachBtn");
const fileInput = $("fileUploadInput");
const attachContainer = $("attachmentContainer");
const attachName = $("attachmentName");
const attachSize = $("attachmentSize");
const removeAttachBtn = $("removeAttachmentBtn");

if (attachBtn && fileInput) {
  attachBtn.onclick = () => {
    if (!isAgentBusy) {
      fileInput.click();
    }
  };
}

if (fileInput) {
  fileInput.onchange = async () => {
    const file = fileInput.files?.[0];
    if (!file) return;

    try {
      if (attachBtn) attachBtn.classList.add("uploading");
      setStatus("Uploading file…", "busy");

      const formData = new FormData();
      formData.append("file", file);
      if (currentSessionId) {
        formData.append("session_id", currentSessionId);
      }

      const res = await fetch(`${API}/api/files/upload`, {
        method: "POST",
        body: formData
      });

      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || `Upload failed with status ${res.status}`);
      }

      const data = await res.json();
      currentAttachment = {
        path: data.path,
        filename: file.name,
        size: file.size,
        format: data.format,
        summary: data.summary
      };

      if (attachName) attachName.textContent = file.name;
      if (attachSize) {
        const kb = (file.size / 1024).toFixed(1);
        attachSize.textContent = `(${kb} KB)`;
      }
      if (attachContainer) attachContainer.classList.remove("hidden");
      setStatus("Document attached", "online");

    } catch (err) {
      console.error("File upload failed:", err);
      setStatus("Upload error", "error");
      alert(`Could not upload document: ${err.message}`);
    } finally {
      if (attachBtn) attachBtn.classList.remove("uploading");
      fileInput.value = "";
    }
  };
}

const clearAttachment = () => {
  currentAttachment = null;
  if (attachContainer) attachContainer.classList.add("hidden");
  if (attachName) attachName.textContent = "";
  if (attachSize) attachSize.textContent = "";
};

if (removeAttachBtn) {
  removeAttachBtn.onclick = clearAttachment;
}

// ---------- 2-Way Message Rendering ----------
const appendUserMessage = (text, attachment = null) => {
  removeWelcome();
  const container = $("chatMessages");
  if (!container) return;

  const wrapper = document.createElement("div");
  wrapper.className = "msg-wrapper user";

  let attachBadge = "";
  if (attachment && attachment.filename) {
    attachBadge = `<div class="msg-attachment-badge">📎 ${esc(attachment.filename)}</div>`;
  }

  wrapper.innerHTML = `
    <div class="msg-bubble">
      ${attachBadge}
      <div>${esc(text)}</div>
    </div>
  `;
  container.appendChild(wrapper);
  scrollToBottom();
};

const appendAgentMessage = ({ text, actions = [], isError = false }) => {
  removeWelcome();
  const container = $("chatMessages");
  if (!container) return;

  const wrapper = document.createElement("div");
  wrapper.className = `msg-wrapper agent${isError ? " error" : ""}`;

  let actionsHtml = "";
  if (Array.isArray(actions) && actions.length > 0) {
    const pills = actions.map((act) => {
      const isOk = act.ok !== false;
      const actText = typeof act === "string" ? act : (act.text || act.result || act.type || "Action");
      const icon = isOk ? "✓" : "✗";
      return `<div class="action-pill${isOk ? "" : " failed"}"><span>${icon}</span><span>${esc(actText)}</span></div>`;
    }).join("");
    actionsHtml = `<div class="actions-tray">${pills}</div>`;
  }

  wrapper.innerHTML = `
    <div class="msg-bubble">${esc(text)}</div>
    ${actionsHtml}
  `;
  container.appendChild(wrapper);
  scrollToBottom();
};

const appendSystemNotice = (text) => {
  const container = $("chatMessages");
  if (!container) return;

  const wrapper = document.createElement("div");
  wrapper.className = "msg-wrapper system";
  wrapper.innerHTML = `
    <div class="system-notice">${esc(text)}</div>
  `;
  container.appendChild(wrapper);
  scrollToBottom();
};

const appendThinkingBubble = (initialText = "Thinking…") => {
  removeWelcome();
  const container = $("chatMessages");
  if (!container) return null;

  const bubble = document.createElement("div");
  bubble.className = "thinking-bubble";
  bubble.innerHTML = `
    <span class="thinking-text">${esc(initialText)}</span>
    <span class="thinking-dots">
      <span class="thinking-dot"></span>
      <span class="thinking-dot"></span>
      <span class="thinking-dot"></span>
    </span>
  `;
  container.appendChild(bubble);
  scrollToBottom();
  return bubble;
};

const updateThinkingBubble = (bubbleEl, text) => {
  if (!bubbleEl) return;
  const textEl = bubbleEl.querySelector(".thinking-text");
  if (textEl) textEl.textContent = text;
  scrollToBottom();
};

// ---------- Browser Tab Scanning & Actions ----------
const getActiveTab = async () => {
  let [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  if (!tab) {
    [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  }
  return tab;
};

const scanActiveTab = async (tabId) => {
  try {
    await chrome.scripting.executeScript({ target: { tabId }, files: ["content.js"] });
    const [res] = await chrome.scripting.executeScript({
      target: { tabId },
      func: (maxChars) => {
        if (window.__aetherAgent && typeof window.__aetherAgent.scan === "function") {
          return window.__aetherAgent.scan(maxChars);
        }
        return {
          url: window.location.href,
          title: document.title,
          page_text: (document.body ? document.body.innerText : "").slice(0, maxChars),
          elements: []
        };
      },
      args: [15000]
    });
    return res?.result || { url: "", title: "", page_text: "", elements: [] };
  } catch (err) {
    console.warn("Could not scan active tab:", err);
    return { url: "", title: "", page_text: "", elements: [] };
  }
};

const waitForTabLoad = (tabId, maxWaitMs = 5000) =>
  new Promise((resolve) => {
    let settled = false;
    const finish = () => {
      if (settled) return;
      settled = true;
      chrome.tabs.onUpdated.removeListener(onUpdated);
      clearTimeout(timer);
      resolve();
    };
    const onUpdated = (updatedTabId, changeInfo) => {
      if (updatedTabId === tabId && changeInfo.status === "complete") {
        finish();
      }
    };
    const timer = setTimeout(finish, maxWaitMs);
    chrome.tabs.onUpdated.addListener(onUpdated);
    chrome.tabs.get(tabId).then((t) => {
      if (t && t.status === "complete") {
        finish();
      }
    }).catch(() => finish());
  });

const executeTabAction = async (tabId, action) => {
  try {
    if (typeof AetherRunner !== "undefined" && typeof AetherRunner.runAction === "function") {
      return await AetherRunner.runAction(tabId, action);
    }
    if (action.type === "navigate") {
      const targetUrl = action.url || action.path || "";
      const validUrl = /^https?:\/\//i.test(targetUrl) ? targetUrl : `https://${targetUrl}`;
      await chrome.tabs.update(tabId, { url: validUrl });
      await waitForTabLoad(tabId, 5000);
      return { ok: true, result: `Navigated to ${validUrl}` };
    }
    await chrome.scripting.executeScript({ target: { tabId }, files: ["content.js"] }).catch(() => {});
    const [res] = await chrome.scripting.executeScript({
      target: { tabId },
      func: (a) => window.__aetherAgent ? window.__aetherAgent.exec(a) : { ok: false, error: "Content agent not ready" },
      args: [action]
    });
    return res?.result || { ok: true, result: `${action.type} completed` };
  } catch (err) {
    return { ok: false, error: err.message };
  }
};

// ---------- 2-Way Turn Loop Execution ----------
const handleUserMessage = async (rawText) => {
  const text = rawText.trim();
  if (!text && !currentAttachment) return;
  if (isAgentBusy) return;

  const attached = currentAttachment;
  clearAttachment();

  isAgentBusy = true;
  setInputEnabled(false);
  setStatus("Thinking…", "busy");

  // 1. Show user message with attachment badge if present
  appendUserMessage(text || `(Attached document: ${attached.filename})`, attached);

  // 2. Announce active session to backend
  announceSession(currentSessionId);

  // 3. Show thinking indicator
  const thinkingEl = appendThinkingBubble("Connecting to Aether…");

  const MAX_TURNS = 10;
  const executedActionsHistory = [];
  let finalSay = "";

  try {
    const tab = await getActiveTab();
    const tabId = tab?.id;

    if (thinkingEl) updateThinkingBubble(thinkingEl, "Scanning current page…");
    let pageScan = tabId ? await scanActiveTab(tabId) : { url: "", title: "", page_text: "", elements: [] };

    let requestBody = {
      session_id: currentSessionId,
      message: text || `Please inspect the attached file: ${attached.filename}`,
      page_state: pageScan,
      sender: "USER",
      file_path: attached?.path || undefined
    };

    for (let turn = 0; turn < MAX_TURNS; turn++) {
      if (thinkingEl) {
        updateThinkingBubble(
          thinkingEl,
          turn === 0
            ? (attached ? `Reading ${attached.filename} & reasoning…` : "Reasoning with site memory…")
            : "Planning next step…"
        );
      }

      const response = await fetch(`${API}/api/agent/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(requestBody)
      });

      if (!response.ok) {
        const errorData = await response.json().catch(() => ({}));
        throw new Error(errorData.detail || `Backend error HTTP ${response.status}`);
      }

      const turnResult = await response.json();
      finalSay = turnResult.say || finalSay;
      const actions = Array.isArray(turnResult.actions) ? turnResult.actions : [];

      if (finalSay && thinkingEl) {
        updateThinkingBubble(thinkingEl, finalSay);
      }

      // Execute actions on the active tab
      const stepResults = [];
      if (actions.length > 0 && tabId) {
        setStatus("Executing…", "busy");
        for (const act of actions) {
          if (thinkingEl) updateThinkingBubble(thinkingEl, `Running: ${act.type || "action"}…`);
          const actRes = await executeTabAction(tabId, act);
          const actSummary = actRes.ok ? actRes.result : `${act.type} failed: ${actRes.error}`;
          executedActionsHistory.push({ text: actSummary, ok: actRes.ok });
          stepResults.push({ action: act, ...actRes });
        }
      }

      // If agent wants to continue observing after actions
      if (turnResult.continue && stepResults.length > 0 && tabId) {
        setStatus("Observing…", "busy");
        if (thinkingEl) updateThinkingBubble(thinkingEl, "Observing page update…");
        await waitForTabLoad(tabId, 1500);
        pageScan = await scanActiveTab(tabId);
        requestBody = {
          session_id: currentSessionId,
          observation: stepResults,
          page_state: pageScan,
          sender: "USER"
        };
        continue;
      }

      // Turn completed
      break;
    }

    // Done with execution loop
    if (thinkingEl) thinkingEl.remove();

    appendAgentMessage({
      text: finalSay || "I've completed your request.",
      actions: executedActionsHistory
    });

  } catch (err) {
    console.error("Agent chat turn failed:", err);
    if (thinkingEl) thinkingEl.remove();
    appendAgentMessage({
      text: `Error communicating with agent: ${err.message}`,
      isError: true
    });
  } finally {
    isAgentBusy = false;
    setInputEnabled(true);
    setStatus("Ready", "online");
  }
};

// Form submit & Keyboard listeners
const chatForm = $("chatForm");
const chatInput = $("chatInput");

if (chatForm) {
  chatForm.onsubmit = async (e) => {
    e.preventDefault();
    if (!chatInput) return;
    const val = chatInput.value;
    chatInput.value = "";
    await handleUserMessage(val);
  };
}

if (chatInput) {
  // Enter without shift submits; Shift+Enter creates a newline
  chatInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      if (chatForm) {
        chatForm.requestSubmit();
      }
    }
  });
}

// Clear chat button
const clearBtn = $("clearChatBtn");
if (clearBtn) {
  clearBtn.onclick = () => {
    currentSessionId = `sess_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`;
    localStorage.setItem("aether_active_session", currentSessionId);
    clearAttachment();
    announceSession(currentSessionId);

    const container = $("chatMessages");
    if (container) {
      container.innerHTML = `
        <div class="chat-welcome">
          <div class="welcome-icon">⚡</div>
          <div class="welcome-title">New Conversation</div>
          <div class="welcome-desc">Your AI browser assistant is ready. What would you like to do on this page?</div>
        </div>
      `;
    }
    setStatus("Ready", "online");
  };
}

// Announce session to backend
const announceSession = async (sid) => {
  try {
    await fetch(`${API}/api/chat/active-session`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sid })
    });
  } catch (e) {}
};

// ---------- Background WebSocket for Memory Notifications ----------
const connectWebSocket = () => {
  if (reconnectTimer) clearTimeout(reconnectTimer);
  if (chatWs) {
    try { chatWs.close(); } catch (e) {}
    chatWs = null;
  }

  const wsBase = API.replace(/^http/, "ws");
  const wsUrl = `${wsBase}/api/ws/chat`;

  try {
    chatWs = new WebSocket(wsUrl);

    chatWs.onopen = () => {
      setStatus(isAgentBusy ? "Busy" : "Ready", isAgentBusy ? "busy" : "online");
      announceSession(currentSessionId);
    };

    chatWs.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        if (data.type === "message" && data.message) {
          const msg = data.message;
          if (msg.id && seenWsMessageIds.has(msg.id)) return;
          if (msg.id) seenWsMessageIds.add(msg.id);

          // If memory or file ingestion notifications arrive, display clean system notice
          if (msg.sender === "SYSTEM" && typeof msg.text === "string" && (msg.text.includes("Memory") || msg.text.includes("Ingested") || msg.text.includes("Uploaded"))) {
            appendSystemNotice(msg.text);
          }
        }
      } catch (err) {}
    };

    chatWs.onclose = () => {
      reconnectTimer = setTimeout(connectWebSocket, 3000);
    };

    chatWs.onerror = () => {
      try { chatWs.close(); } catch (e) {}
    };
  } catch (err) {
    reconnectTimer = setTimeout(connectWebSocket, 3000);
  }
};
