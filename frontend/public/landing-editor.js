(() => {
  "use strict";

  if (window.__landingEditorInitialized) return;
  window.__landingEditorInitialized = true;

  const SINGLE_LINE_FIELDS = new Set([
    "heroEyebrow",
    "heroTitle",
    "heroTagline",
    "aboutHeading",
    "galleryHeading",
    "galleryNote",
    "bookingEyebrow",
    "bookingHeading",
    "footerText",
  ]);

  const MULTILINE_FIELDS = new Set([
    "aboutParagraph1",
    "aboutParagraph2",
    "bookingIntro",
  ]);

  const ALL_FIELDS = [...SINGLE_LINE_FIELDS, ...MULTILINE_FIELDS];

  const state = {
    editing: false,
    loading: false,
    saving: false,
    dirty: false,
    savedContent: null,
    mediaBySlot: {},
    status: null, // { type: "ok" | "error", message: string, showLoginLink?: boolean }
    fieldListeners: [],
    mediaOverlays: [],
  };

  function injectStyles() {
    if (document.getElementById("landing-editor-styles")) return;
    const style = document.createElement("style");
    style.id = "landing-editor-styles";
    style.textContent = `
      body.le-editing [data-landing-field] {
        outline: 1.5px dashed rgba(255, 73, 108, 0.55);
        outline-offset: 4px;
        border-radius: 6px;
        cursor: text;
        transition: outline-color 150ms ease, background-color 150ms ease;
      }
      body.le-editing [data-landing-field]:hover {
        outline-color: rgba(255, 73, 108, 0.85);
        background-color: rgba(255, 255, 255, 0.04);
      }
      body.le-editing [data-landing-field]:focus {
        outline: 2px solid #ff496c;
        outline-offset: 4px;
        background-color: rgba(255, 255, 255, 0.07);
      }
      body.le-editing .gallery-note {
        display: block !important;
      }
      body.le-editing .reveal {
        opacity: 1 !important;
        transform: none !important;
      }

      .le-bar-wrap {
        position: fixed;
        right: 16px;
        bottom: 16px;
        z-index: 9999;
        display: flex;
        flex-direction: column;
        align-items: flex-end;
        gap: 8px;
        max-width: calc(100vw - 32px);
        font-family: "DM Sans", system-ui, -apple-system, sans-serif;
      }
      .le-status {
        display: flex;
        align-items: center;
        gap: 10px;
        padding: 9px 12px;
        border-radius: 12px;
        font-size: 12px;
        line-height: 1.4;
        backdrop-filter: blur(12px);
        box-shadow: 0 10px 28px rgba(0, 0, 0, 0.45);
        max-width: min(440px, calc(100vw - 32px));
      }
      .le-status--ok {
        background: rgba(10, 32, 24, 0.94);
        border: 1px solid rgba(52, 211, 153, 0.45);
        color: #d1fae5;
      }
      .le-status--error {
        background: rgba(45, 12, 18, 0.95);
        border: 1px solid rgba(251, 113, 133, 0.55);
        color: #ffe4e6;
      }
      .le-status a {
        color: #fda4af;
        text-decoration: underline;
        font-weight: 600;
        white-space: nowrap;
      }
      .le-status-close {
        background: transparent;
        border: none;
        color: inherit;
        opacity: 0.75;
        cursor: pointer;
        font-size: 15px;
        line-height: 1;
        padding: 2px 4px;
      }
      .le-status-close:hover {
        opacity: 1;
      }

      .le-bar {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: 6px;
        padding: 8px 10px;
        border-radius: 14px;
        background: rgba(14, 14, 18, 0.92);
        border: 1px solid rgba(255, 255, 255, 0.16);
        box-shadow: 0 12px 32px rgba(0, 0, 0, 0.55);
        backdrop-filter: blur(12px);
        color: #f4f0ef;
      }
      .le-badge {
        font-size: 11px;
        font-weight: 600;
        letter-spacing: 0.04em;
        text-transform: uppercase;
        color: #ff6683;
        padding: 0 6px 0 4px;
      }
      .le-btn {
        appearance: none;
        border: 1px solid rgba(255, 255, 255, 0.16);
        background: rgba(255, 255, 255, 0.08);
        color: #f4f0ef;
        font-family: inherit;
        font-size: 12px;
        font-weight: 600;
        line-height: 1;
        padding: 8px 11px;
        border-radius: 9px;
        cursor: pointer;
        text-decoration: none;
        display: inline-flex;
        align-items: center;
        gap: 5px;
        transition: background-color 140ms ease, border-color 140ms ease, opacity 140ms ease;
      }
      .le-btn:hover:not(:disabled) {
        background: rgba(255, 255, 255, 0.16);
        border-color: rgba(255, 255, 255, 0.28);
      }
      .le-btn:disabled {
        opacity: 0.45;
        cursor: not-allowed;
      }
      .le-btn--primary {
        background: #d2143a;
        border-color: #ff496c;
        color: #ffffff;
      }
      .le-btn--primary:hover:not(:disabled) {
        background: #e11d48;
        border-color: #ff6683;
      }
      .le-btn--danger {
        background: rgba(190, 18, 60, 0.2);
        border-color: rgba(251, 113, 133, 0.4);
        color: #fecdd3;
      }
      .le-btn--danger:hover:not(:disabled) {
        background: rgba(190, 18, 60, 0.35);
      }

      .le-media-overlay {
        position: absolute;
        display: flex;
        align-items: center;
        gap: 6px;
        padding: 6px;
        border-radius: 10px;
        background: rgba(10, 10, 14, 0.84);
        border: 1px solid rgba(255, 255, 255, 0.18);
        backdrop-filter: blur(8px);
        box-shadow: 0 6px 18px rgba(0, 0, 0, 0.45);
      }
      .le-media-overlay--hero {
        top: 16px;
        right: 16px;
        z-index: 20;
      }
      .le-media-overlay--portrait {
        bottom: 12px;
        right: 12px;
        z-index: 10;
      }
      .le-media-btn {
        appearance: none;
        border: 1px solid rgba(255, 255, 255, 0.22);
        background: rgba(255, 255, 255, 0.12);
        color: #ffffff;
        font-family: "DM Sans", system-ui, sans-serif;
        font-size: 11px;
        font-weight: 600;
        line-height: 1;
        padding: 6px 9px;
        border-radius: 7px;
        cursor: pointer;
        transition: background-color 140ms ease, opacity 140ms ease;
      }
      .le-media-btn:hover:not(:disabled) {
        background: rgba(255, 255, 255, 0.22);
      }
      .le-media-btn:disabled {
        opacity: 0.5;
        cursor: wait;
      }
      .le-media-btn--replace {
        background: #d2143a;
        border-color: #ff496c;
      }
      .le-media-btn--replace:hover:not(:disabled) {
        background: #e11d48;
      }
      .le-file-input {
        display: none;
      }
    `;
    document.head.appendChild(style);
  }

  function normalizeFieldValue(key, rawValue) {
    const text = String(rawValue || "").replace(/\r\n/g, "\n").replace(/\r/g, "\n");
    if (SINGLE_LINE_FIELDS.has(key)) {
      return text.replace(/\n+/g, " ").trim();
    }
    return text.trim();
  }

  function readFieldFromDom(key) {
    const el = document.querySelector(`[data-landing-field="${key}"]`);
    if (!el) return "";
    if (MULTILINE_FIELDS.has(key)) {
      return normalizeFieldValue(key, el.innerText);
    }
    return normalizeFieldValue(key, el.textContent);
  }

  function writeContentToDom(content) {
    for (const key of ALL_FIELDS) {
      const el = document.querySelector(`[data-landing-field="${key}"]`);
      if (el && typeof content[key] === "string") {
        el.textContent = content[key];
      }
    }
  }

  function collectContentFromDom() {
    const data = {};
    for (const key of ALL_FIELDS) {
      data[key] = readFieldFromDom(key);
    }
    return data;
  }

  function computeDirty() {
    if (!state.savedContent) return false;
    for (const key of ALL_FIELDS) {
      if (readFieldFromDom(key) !== state.savedContent[key]) {
        return true;
      }
    }
    return false;
  }

  function setStatus(type, message, showLoginLink = false) {
    state.status = { type, message, showLoginLink };
    renderToolbar();
  }

  function clearStatus() {
    state.status = null;
    renderToolbar();
  }

  async function parseErrorDetail(res) {
    try {
      const data = await res.json();
      if (typeof data?.detail === "string" && data.detail.trim()) {
        return data.detail.trim();
      }
      if (Array.isArray(data?.detail) && data.detail.length > 0) {
        const first = data.detail[0];
        const loc = Array.isArray(first?.loc) ? first.loc[first.loc.length - 1] : "";
        const msg = first?.msg || "Validation failed.";
        return loc ? `${loc}: ${msg}` : msg;
      }
    } catch (_) {
      // ignore non-JSON body
    }
    return `Request failed (${res.status}).`;
  }

  function insertPlainTextAtSelection(text) {
    if (document.queryCommandSupported && document.queryCommandSupported("insertText")) {
      document.execCommand("insertText", false, text);
      return;
    }
    const selection = window.getSelection();
    if (!selection || selection.rangeCount === 0) return;
    const range = selection.getRangeAt(0);
    range.deleteContents();
    const textNode = document.createTextNode(text);
    range.insertNode(textNode);
    range.setStartAfter(textNode);
    range.collapse(true);
    selection.removeAllRanges();
    selection.addRange(range);
  }

  function bindFieldEditing() {
    unbindFieldEditing();
    for (const key of ALL_FIELDS) {
      const el = document.querySelector(`[data-landing-field="${key}"]`);
      if (!el) continue;
      el.setAttribute("contenteditable", "true");
      el.setAttribute("spellcheck", "true");

      const onInput = () => {
        const nextDirty = computeDirty();
        if (nextDirty !== state.dirty) {
          state.dirty = nextDirty;
          renderToolbar();
        }
      };

      const onKeyDown = (event) => {
        if (SINGLE_LINE_FIELDS.has(key) && event.key === "Enter") {
          event.preventDefault();
        }
      };

      const onPaste = (event) => {
        event.preventDefault();
        const raw = (event.clipboardData || window.clipboardData)?.getData("text/plain") || "";
        const sanitized = SINGLE_LINE_FIELDS.has(key)
          ? raw.replace(/[\r\n]+/g, " ")
          : raw.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
        insertPlainTextAtSelection(sanitized);
        onInput();
      };

      el.addEventListener("input", onInput);
      el.addEventListener("keydown", onKeyDown);
      el.addEventListener("paste", onPaste);
      state.fieldListeners.push({ el, onInput, onKeyDown, onPaste });
    }
  }

  function unbindFieldEditing() {
    for (const entry of state.fieldListeners) {
      entry.el.removeAttribute("contenteditable");
      entry.el.removeAttribute("spellcheck");
      entry.el.removeEventListener("input", entry.onInput);
      entry.el.removeEventListener("keydown", entry.onKeyDown);
      entry.el.removeEventListener("paste", entry.onPaste);
    }
    state.fieldListeners = [];
  }

  function clearMediaOverlays() {
    for (const overlay of state.mediaOverlays) {
      overlay.remove();
    }
    state.mediaOverlays = [];
  }

  function updateSlotMediaElement(slotEl, url, kind) {
    const cacheBusted = url.includes("?") ? `${url}&t=${Date.now()}` : `${url}?t=${Date.now()}`;
    if (kind === "video") {
      const video = slotEl.querySelector("video");
      if (video) {
        video.src = cacheBusted;
        video.load();
        video.play().catch(() => {});
      }
      return;
    }
    const img = slotEl.querySelector("img");
    if (img) {
      img.src = cacheBusted;
    }
  }

  function renderMediaOverlays() {
    clearMediaOverlays();
    const slotElements = document.querySelectorAll("[data-landing-slot]");
    slotElements.forEach((slotEl) => {
      const slotId = slotEl.getAttribute("data-landing-slot");
      if (!slotId) return;
      const item = state.mediaBySlot[slotId];
      if (!item) return;

      const overlay = document.createElement("div");
      overlay.className = `le-media-overlay ${
        slotId === "hero" ? "le-media-overlay--hero" : "le-media-overlay--portrait"
      }`;
      overlay.setAttribute("data-le-slot-overlay", slotId);

      const fileInput = document.createElement("input");
      fileInput.type = "file";
      fileInput.className = "le-file-input";
      fileInput.accept =
        item.kind === "video" ? "video/mp4,video/webm" : "image/jpeg,image/png,image/webp";

      const replaceBtn = document.createElement("button");
      replaceBtn.type = "button";
      replaceBtn.className = "le-media-btn le-media-btn--replace";
      replaceBtn.textContent = "Replace";
      replaceBtn.title = `Replace ${item.label}`;

      let resetBtn = null;
      if (item.isCustom) {
        resetBtn = document.createElement("button");
        resetBtn.type = "button";
        resetBtn.className = "le-media-btn";
        resetBtn.textContent = "Reset";
        resetBtn.title = `Reset ${item.label} to default`;
      }

      const setSlotBusy = (busy, labelText) => {
        replaceBtn.disabled = busy;
        replaceBtn.textContent = busy ? labelText : "Replace";
        if (resetBtn) resetBtn.disabled = busy;
      };

      replaceBtn.addEventListener("click", (event) => {
        event.preventDefault();
        event.stopPropagation();
        fileInput.value = "";
        fileInput.click();
      });

      fileInput.addEventListener("change", async () => {
        const file = fileInput.files && fileInput.files[0];
        if (!file) return;
        setSlotBusy(true, "Uploading...");
        clearStatus();
        try {
          const formData = new FormData();
          formData.append("file", file);
          const res = await fetch(`/api/settings/landing-media/${encodeURIComponent(slotId)}`, {
            method: "POST",
            credentials: "same-origin",
            body: formData,
          });
          if (!res.ok) {
            const detail = await parseErrorDetail(res);
            setStatus("error", detail, res.status === 401 || res.status === 403);
            setSlotBusy(false, "Replace");
            return;
          }
          const payload = await res.json();
          const updatedItem = payload.item;
          state.mediaBySlot[slotId] = updatedItem;
          updateSlotMediaElement(slotEl, updatedItem.url, updatedItem.kind);
          renderMediaOverlays();
          setStatus("ok", `${updatedItem.label} updated.`);
        } catch (err) {
          setStatus("error", `Upload failed: ${err?.message || "network error"}`);
          setSlotBusy(false, "Replace");
        }
      });

      if (resetBtn) {
        resetBtn.addEventListener("click", async (event) => {
          event.preventDefault();
          event.stopPropagation();
          setSlotBusy(true, "Resetting...");
          clearStatus();
          try {
            const res = await fetch(`/api/settings/landing-media/${encodeURIComponent(slotId)}`, {
              method: "DELETE",
              credentials: "same-origin",
            });
            if (!res.ok) {
              const detail = await parseErrorDetail(res);
              setStatus("error", detail, res.status === 401 || res.status === 403);
              setSlotBusy(false, "Replace");
              return;
            }
            const payload = await res.json();
            const updatedItem = payload.item;
            state.mediaBySlot[slotId] = updatedItem;
            updateSlotMediaElement(slotEl, updatedItem.url, updatedItem.kind);
            renderMediaOverlays();
            setStatus("ok", `${updatedItem.label} reset to default.`);
          } catch (err) {
            setStatus("error", `Reset failed: ${err?.message || "network error"}`);
            setSlotBusy(false, "Replace");
          }
        });
      }

      overlay.appendChild(replaceBtn);
      if (resetBtn) overlay.appendChild(resetBtn);
      overlay.appendChild(fileInput);
      slotEl.appendChild(overlay);
      state.mediaOverlays.push(overlay);
    });
  }

  async function enterEditMode() {
    if (state.editing || state.loading) return;
    state.loading = true;
    clearStatus();
    renderToolbar();

    try {
      const [contentRes, mediaRes] = await Promise.all([
        fetch("/api/settings/landing-content", { credentials: "same-origin" }),
        fetch("/api/settings/landing-media", { credentials: "same-origin" }),
      ]);

      if (!contentRes.ok) {
        const detail = await parseErrorDetail(contentRes);
        setStatus("error", detail, contentRes.status === 401 || contentRes.status === 403);
        state.loading = false;
        renderToolbar();
        return;
      }

      if (!mediaRes.ok) {
        const detail = await parseErrorDetail(mediaRes);
        setStatus("error", detail, mediaRes.status === 401 || mediaRes.status === 403);
        state.loading = false;
        renderToolbar();
        return;
      }

      const contentPayload = await contentRes.json();
      const mediaPayload = await mediaRes.json();

      state.savedContent = { ...contentPayload.content };
      state.mediaBySlot = {};
      for (const item of mediaPayload.items || []) {
        state.mediaBySlot[item.slotId] = item;
      }

      writeContentToDom(state.savedContent);
      document.body.classList.add("le-editing");
      bindFieldEditing();
      renderMediaOverlays();

      state.editing = true;
      state.dirty = false;
      state.loading = false;
      renderToolbar();
    } catch (err) {
      state.loading = false;
      setStatus("error", `Could not load editor data: ${err?.message || "network error"}`);
      renderToolbar();
    }
  }

  function exitEditMode() {
    if (!state.editing) return;
    if (state.dirty) {
      const ok = window.confirm("You have unsaved text edits. Discard them and exit edit mode?");
      if (!ok) return;
      if (state.savedContent) {
        writeContentToDom(state.savedContent);
      }
    }
    unbindFieldEditing();
    clearMediaOverlays();
    document.body.classList.remove("le-editing");
    state.editing = false;
    state.dirty = false;
    clearStatus();
    renderToolbar();
  }

  async function saveTextChanges() {
    if (!state.editing || state.saving || !state.dirty) return;
    const payload = collectContentFromDom();
    for (const key of ALL_FIELDS) {
      if (!payload[key]) {
        setStatus("error", `Field "${key}" cannot be blank.`);
        return;
      }
    }

    state.saving = true;
    clearStatus();
    renderToolbar();

    try {
      const res = await fetch("/api/settings/landing-content", {
        method: "PUT",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        const detail = await parseErrorDetail(res);
        state.saving = false;
        setStatus("error", detail, res.status === 401 || res.status === 403);
        return;
      }
      const data = await res.json();
      state.savedContent = { ...data.content };
      writeContentToDom(state.savedContent);
      state.dirty = false;
      state.saving = false;
      setStatus("ok", "Page text saved.");
    } catch (err) {
      state.saving = false;
      setStatus("error", `Save failed: ${err?.message || "network error"}`);
    }
  }

  function discardTextChanges() {
    if (!state.editing || !state.savedContent) return;
    writeContentToDom(state.savedContent);
    state.dirty = false;
    setStatus("ok", "Unsaved text changes discarded.");
  }

  async function resetTextToDefaults() {
    if (!state.editing || state.saving) return;
    const confirmed = window.confirm("Reset all landing page text back to the default copy?");
    if (!confirmed) return;

    state.saving = true;
    clearStatus();
    renderToolbar();

    try {
      const res = await fetch("/api/settings/landing-content", {
        method: "DELETE",
        credentials: "same-origin",
      });
      if (!res.ok) {
        const detail = await parseErrorDetail(res);
        state.saving = false;
        setStatus("error", detail, res.status === 401 || res.status === 403);
        return;
      }
      const data = await res.json();
      state.savedContent = { ...data.content };
      writeContentToDom(state.savedContent);
      state.dirty = false;
      state.saving = false;
      setStatus("ok", "Page text reset to defaults.");
    } catch (err) {
      state.saving = false;
      setStatus("error", `Reset failed: ${err?.message || "network error"}`);
    }
  }

  let wrapEl = null;

  function renderToolbar() {
    if (!wrapEl) {
      wrapEl = document.createElement("div");
      wrapEl.className = "le-bar-wrap";
      wrapEl.setAttribute("data-landing-editor-bar", "true");
      document.body.appendChild(wrapEl);
    }

    wrapEl.innerHTML = "";

    if (state.status) {
      const statusEl = document.createElement("div");
      statusEl.className = `le-status ${
        state.status.type === "error" ? "le-status--error" : "le-status--ok"
      }`;
      const msgSpan = document.createElement("span");
      msgSpan.textContent = state.status.message;
      statusEl.appendChild(msgSpan);

      if (state.status.showLoginLink) {
        const loginLink = document.createElement("a");
        loginLink.href = "/settings";
        loginLink.textContent = "Sign in";
        statusEl.appendChild(loginLink);
      }

      const closeBtn = document.createElement("button");
      closeBtn.type = "button";
      closeBtn.className = "le-status-close";
      closeBtn.setAttribute("aria-label", "Dismiss message");
      closeBtn.textContent = "\u00d7";
      closeBtn.addEventListener("click", clearStatus);
      statusEl.appendChild(closeBtn);
      wrapEl.appendChild(statusEl);
    }

    const bar = document.createElement("div");
    bar.className = "le-bar";

    if (!state.editing) {
      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "le-btn le-btn--primary";
      editBtn.textContent = state.loading ? "Loading..." : "Edit Page";
      editBtn.disabled = state.loading;
      editBtn.addEventListener("click", () => {
        void enterEditMode();
      });
      bar.appendChild(editBtn);

      const settingsLink = document.createElement("a");
      settingsLink.className = "le-btn";
      settingsLink.href = "/settings";
      settingsLink.textContent = "Settings";
      bar.appendChild(settingsLink);
    } else {
      const badge = document.createElement("span");
      badge.className = "le-badge";
      badge.textContent = state.dirty ? "Editing *" : "Editing";
      bar.appendChild(badge);

      const saveBtn = document.createElement("button");
      saveBtn.type = "button";
      saveBtn.className = "le-btn le-btn--primary";
      saveBtn.textContent = state.saving ? "Saving..." : "Save Text";
      saveBtn.disabled = !state.dirty || state.saving;
      saveBtn.addEventListener("click", () => {
        void saveTextChanges();
      });
      bar.appendChild(saveBtn);

      const discardBtn = document.createElement("button");
      discardBtn.type = "button";
      discardBtn.className = "le-btn";
      discardBtn.textContent = "Discard";
      discardBtn.disabled = !state.dirty || state.saving;
      discardBtn.addEventListener("click", discardTextChanges);
      bar.appendChild(discardBtn);

      const resetBtn = document.createElement("button");
      resetBtn.type = "button";
      resetBtn.className = "le-btn le-btn--danger";
      resetBtn.textContent = "Reset Text";
      resetBtn.disabled = state.saving;
      resetBtn.addEventListener("click", () => {
        void resetTextToDefaults();
      });
      bar.appendChild(resetBtn);

      const doneBtn = document.createElement("button");
      doneBtn.type = "button";
      doneBtn.className = "le-btn";
      doneBtn.textContent = "Done";
      doneBtn.disabled = state.saving;
      doneBtn.addEventListener("click", exitEditMode);
      bar.appendChild(doneBtn);

      const settingsLink = document.createElement("a");
      settingsLink.className = "le-btn";
      settingsLink.href = "/settings";
      settingsLink.textContent = "Settings";
      bar.appendChild(settingsLink);
    }

    wrapEl.appendChild(bar);
  }

  window.addEventListener("beforeunload", (event) => {
    if (state.editing && state.dirty) {
      event.preventDefault();
      event.returnValue = "";
    }
  });

  function init() {
    injectStyles();
    renderToolbar();
    const params = new URLSearchParams(window.location.search);
    if (params.get("edit") === "1") {
      void enterEditMode();
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
