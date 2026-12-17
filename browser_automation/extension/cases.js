// Case search helpers: find result links on a listing/search page and extract a full case document.
(() => {
  if (window.__aetherCases) return;
  const clean = (t) => (t || "").replace(/\u00a0/g, " ").replace(/[ \t]+/g, " ").replace(/\s*\n\s*/g, "\n").trim();
  const one = (t) => clean(t).replace(/\n+/g, " ");
  const SKIP = "nav,header,footer,aside,script,style,noscript,form,[role=navigation],[role=banner],[role=contentinfo],[aria-hidden=true]";
  const CASE_RE = /\/(cases|judgments?|decisions?)\/|\/viewdoc\/|\/\d{4}\/\d+\.html?$/i;
  const CITE_RE = /[[(]\d{4}[\])]\s+\d*\s*[A-Z][A-Za-z]*(?:\s[A-Z][A-Za-z]*)*\s+\d+/g;
  const abs = (h) => { try { return new URL(h, location.href).href; } catch (e) { return h; } };
  const stripHash = (h) => h.split("#")[0];

  const contentRoot = () => {
    const cands = [...document.querySelectorAll("article, main, [role=main], .the-document, #content, #page-main, .content, .document, body")];
    return cands.reduce((best, el) => ((el.innerText || "").length > (best.innerText || "").length * 0.85 && el !== document.body ? el : best), document.body);
  };

  const signature = (a) => {
    const parts = [];
    let el = a.parentElement;
    for (let i = 0; el && i < 4; i++, el = el.parentElement) parts.push(`${el.tagName}.${(el.className || "").toString().split(" ")[0]}`);
    return parts.join(">");
  };

  const resultLinks = () => {
    const anchors = [...document.querySelectorAll("a[href]")].filter((a) => {
      const href = abs(a.getAttribute("href"));
      return href.startsWith(location.origin) && !a.closest(SKIP) && one(a.innerText).length > 3 && stripHash(href) !== stripHash(location.href);
    });
    let picked = anchors.filter((a) => CASE_RE.test(new URL(a.href).pathname));
    if (picked.length < 3) {
      const groups = {};
      anchors.filter((a) => one(a.innerText).length > 10).forEach((a) => { (groups[signature(a)] ||= []).push(a); });
      picked = Object.values(groups).sort((x, y) => y.length - x.length)[0] || [];
    }
    const seen = new Set();
    const results = [];
    for (const a of picked) {
      const href = stripHash(abs(a.getAttribute("href")));
      if (seen.has(href)) continue;
      seen.add(href);
      const item = a.closest("li, tr, p, div") || a;
      results.push({ href, text: one(a.innerText), snippet: one(item.innerText).slice(0, 400) });
    }
    const next = [...document.querySelectorAll("a[href]")].find((a) => {
      const label = one(`${a.innerText} ${a.getAttribute("aria-label") || ""} ${a.getAttribute("title") || ""}`);
      return (a.rel === "next" || /^(next\b|next page|more results|›|»|>)/i.test(label) || /\bnext\s+\d+/i.test(label)) && stripHash(a.href) !== stripHash(location.href);
    });
    return { results, next: next ? abs(next.getAttribute("href")) : null };
  };

  const linkInfo = (a, sectionIndex) => {
    const raw = a.getAttribute("href") || "";
    const href = abs(raw);
    let internal = false;
    try { internal = new URL(href).host === location.host; } catch (e) { internal = false; }
    return { text: one(a.innerText), href, raw_href: raw, internal, in_page: raw.startsWith("#"), section: sectionIndex };
  };

  const markdown = (el) => {
    let out = "";
    el.childNodes.forEach((n) => {
      if (n.nodeType === 3) out += n.textContent;
      else if (n.nodeType === 1 && !n.matches(SKIP)) {
        if (n.tagName === "A" && n.getAttribute("href")) out += `[${one(n.innerText)}](${abs(n.getAttribute("href"))})`;
        else if (n.tagName === "BR") out += "\n";
        else out += markdown(n);
      }
    });
    return out;
  };

  const isHeading = (el) => {
    if (/^H[1-6]$/.test(el.tagName) || el.getAttribute("role") === "heading") return true;
    const t = one(el.innerText);
    if (!t || t.length > 120 || !/^(P|DIV|CENTER|B|STRONG)$/.test(el.tagName)) return false;
    const bold = [...el.querySelectorAll("b,strong")].map((b) => one(b.innerText)).join(" ");
    const letters = t.replace(/[^A-Za-z]/g, "");
    return (bold.length >= t.length * 0.9 && t.split(" ").length <= 14) || (letters.length > 4 && letters === letters.toUpperCase() && t.split(" ").length <= 12);
  };

  const BLOCK = "h1,h2,h3,h4,h5,h6,p,li,blockquote,pre,table,dt,dd,center,[role=heading]";

  const extractCase = () => {
    const root = contentRoot();
    const sections = [{ title: "Preamble", level: 0, anchor: null, paragraphs: [], links: [] }];
    const allLinks = [];
    const blocks = [...root.querySelectorAll(BLOCK)].filter((el) => !el.closest(SKIP) && !el.parentElement.closest("p,li,table,blockquote,pre,dd"));
    const loose = [...root.querySelectorAll("div")].filter((d) => !d.closest(SKIP) && !d.querySelector("div," + BLOCK) && one(d.innerText).length > 0 && !d.closest(BLOCK));
    const ordered = [...new Set([...blocks, ...loose])].sort((a, b) => (a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1));
    for (const el of ordered) {
      const text = clean(el.innerText);
      if (!text) continue;
      if (isHeading(el)) {
        const anchorEl = el.id ? el : el.querySelector("[id],a[name]");
        sections.push({ title: one(text), level: /^H\d$/.test(el.tagName) ? Number(el.tagName[1]) : 3, anchor: anchorEl ? (anchorEl.id || anchorEl.getAttribute("name")) : null, paragraphs: [], links: [] });
        el.querySelectorAll("a[href]").forEach((a) => { const l = linkInfo(a, sections.length - 1); sections.at(-1).links.push(l); allLinks.push(l); });
        continue;
      }
      const sec = sections.at(-1);
      const idx = sections.length - 1;
      const links = [...el.querySelectorAll("a[href]")].map((a) => linkInfo(a, idx));
      links.forEach((l) => { sec.links.push(l); allLinks.push(l); });
      const para = { text, markdown: clean(markdown(el)), links };
      const num = el.getAttribute("value") || (text.match(/^\[?(\d{1,4})[.\]]\s/) || [])[1];
      if (num) para.number = Number(num);
      if (el.tagName === "TABLE") para.table = [...el.rows].map((r) => [...r.cells].map((c) => one(c.innerText)));
      const anchorEl = el.id ? el : el.querySelector("[id],a[name]");
      if (anchorEl) para.anchor = anchorEl.id || anchorEl.getAttribute("name");
      sec.paragraphs.push(para);
    }
    const out = sections.filter((s) => s.paragraphs.length || s.title !== "Preamble").map((s) => ({ ...s, text: s.paragraphs.map((p) => p.text).join("\n\n") }));

    const metadata = {};
    document.querySelectorAll("meta[name],meta[property]").forEach((m) => { if (m.content) metadata[m.getAttribute("name") || m.getAttribute("property")] = m.content; });
    const fields = {};
    root.querySelectorAll("dt").forEach((dt) => { const dd = dt.nextElementSibling; if (dd && dd.tagName === "DD") fields[one(dt.innerText)] = one(dd.innerText); });
    root.querySelectorAll("tr").forEach((tr) => { if (tr.cells.length === 2 && one(tr.cells[0].innerText).length < 60) fields[one(tr.cells[0].innerText).replace(/:$/, "")] = one(tr.cells[1].innerText); });
    (out[0]?.text || "").split("\n").slice(0, 40).forEach((line) => {
      const m = line.match(/^([A-Z][A-Za-z ()/]{2,40}):\s+(.{1,300})$/);
      if (m && !fields[m[1]]) fields[m[1]] = m[2].trim();
    });
    const heading = one((root.querySelector("h1,h2,title") || {}).innerText || document.title);
    const citations = [...new Set(((`${document.title} ${heading} ${(out[0]?.text || "").slice(0, 3000)}`).match(CITE_RE) || []).map(one))];

    return {
      url: location.href,
      title: one(document.title),
      heading,
      citation: citations[0] || null,
      citations,
      fields,
      metadata,
      sections: out,
      links: allLinks,
      stats: { sections: out.length, paragraphs: out.reduce((n, s) => n + s.paragraphs.length, 0), links: allLinks.length, internal_links: allLinks.filter((l) => l.internal).length, characters: out.reduce((n, s) => n + s.text.length, 0) },
      extracted_at: new Date().toISOString(),
    };
  };

  const highlight = (href) => {
    const a = [...document.querySelectorAll("a[href]")].find((x) => stripHash(abs(x.getAttribute("href"))) === href);
    if (a && window.__aetherAgent?.point) { a.scrollIntoView({ block: "center" }); window.__aetherAgent.point(a, "opening case"); }
    return !!a;
  };

  window.__aetherCases = { resultLinks, extractCase, highlight };
})();
