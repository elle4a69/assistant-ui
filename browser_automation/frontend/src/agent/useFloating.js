import { useCallback, useEffect, useRef, useState } from "react";

const clamp = (v, min, max) => Math.max(min, Math.min(v, max));
const load = (key) => { try { return JSON.parse(localStorage.getItem(key)); } catch (e) { return null; } };

// Persisted floating box: drag via onDragStart, resize via onResizeStart (top-left corner).
export const useFloating = (key, defaults) => {
  const [box, setBox] = useState(() => ({ ...defaults(), ...(load(key) || {}) }));
  const fit = useCallback((b) => {
    const w = clamp(b.w ?? 0, 0, window.innerWidth - 16);
    const h = clamp(b.h ?? 0, 0, window.innerHeight - 16);
    return { ...b, w: b.w ? w : b.w, h: b.h ? h : b.h, x: clamp(b.x, 8, window.innerWidth - (w || 56) - 8), y: clamp(b.y, 8, window.innerHeight - (h || 56) - 8) };
  }, []);
  const ref = useRef(box);
  ref.current = box;
  useEffect(() => { localStorage.setItem(key, JSON.stringify(box)); }, [key, box]);
  useEffect(() => {
    const onResize = () => setBox((b) => fit(b));
    onResize();
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, [fit]);

  const track = (e, apply) => {
    const start = { mx: e.clientX, my: e.clientY, ...ref.current };
    let moved = false;
    const move = (ev) => {
      const dx = ev.clientX - start.mx;
      const dy = ev.clientY - start.my;
      if (Math.abs(dx) + Math.abs(dy) > 4) moved = true;
      if (moved) setBox(fit(apply(start, dx, dy)));
    };
    return new Promise((resolve) => {
      const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); document.body.style.userSelect = ""; resolve(moved); };
      document.body.style.userSelect = "none";
      window.addEventListener("pointermove", move);
      window.addEventListener("pointerup", up);
    });
  };
  const onDragStart = (e) => track(e, (s, dx, dy) => ({ ...s, x: s.x + dx, y: s.y + dy }));
  const onResizeStart = (e) => {
    e.stopPropagation();
    return track(e, (s, dx, dy) => {
      const w = clamp(s.w - dx, 300, 720);
      const h = clamp(s.h - dy, 320, 860);
      return { ...s, w, h, x: s.x + (s.w - w), y: s.y + (s.h - h) };
    });
  };
  return { box, setBox, onDragStart, onResizeStart };
};
