"""Bundle the design docs into one HTML reading copy, and optionally a PDF.

Usage: python build_design_pack.py <docs_dir> <output_html> [<output_pdf>]

Markdown and Mermaid are rendered in the browser from a CDN. The PDF is printed
by headless Chrome (set CHROME to its path if it is not in the default place)
and page numbers are added with PyMuPDF.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

CHROME = os.environ.get("CHROME", r"C:\Program Files\Google\Chrome\Application\chrome.exe")

DOCS = [
    ("01-PRD", "PRD"),
    ("02-UML", "UML diagrams"),
    ("03-HLD", "HLD"),
    ("04-LLD", "LLD"),
    ("05-STRATEGY", "Strategy and plan"),
]

TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>LineageGuard design pack</title>
<style>
  :root { --accent: #0958d9; --ink: #1f2328; --muted: #59636e; --line: #d1d9e0; --bg: #f6f8fa; }
  * { box-sizing: border-box; }
  html { scroll-behavior: smooth; scroll-padding-top: 64px; }
  body { margin: 0; font: 16px/1.6 "Segoe UI", system-ui, -apple-system, sans-serif; color: var(--ink); background: var(--bg); }
  nav { position: sticky; top: 0; z-index: 10; background: #fff; border-bottom: 1px solid var(--line);
        display: flex; gap: 4px; align-items: center; padding: 8px 16px; flex-wrap: wrap; }
  nav strong { margin-right: 12px; color: var(--accent); }
  nav a { padding: 6px 12px; border-radius: 6px; color: var(--ink); text-decoration: none; font-size: 14px; }
  nav a:hover { background: var(--bg); }
  main { max-width: 980px; margin: 0 auto; padding: 16px; }
  section.doc { background: #fff; border: 1px solid var(--line); border-radius: 10px; padding: 8px 40px 32px; margin: 24px 0; }
  h1 { font-size: 30px; border-bottom: 2px solid var(--accent); padding-bottom: 8px; margin-top: 28px; }
  h2 { font-size: 22px; margin-top: 40px; border-bottom: 1px solid var(--line); padding-bottom: 6px; }
  h3 { font-size: 17px; margin-top: 28px; }
  a { color: var(--accent); }
  table { border-collapse: collapse; width: 100%; margin: 16px 0; font-size: 14.5px; display: block; overflow-x: auto; }
  th, td { border: 1px solid var(--line); padding: 7px 11px; text-align: left; vertical-align: top; }
  th { background: var(--bg); }
  code { background: #eff1f3; padding: 1px 5px; border-radius: 4px; font: 13.5px Consolas, "Cascadia Mono", monospace; }
  pre { background: #f6f8fa; border: 1px solid var(--line); border-radius: 8px; padding: 14px; overflow-x: auto; }
  pre code { background: none; padding: 0; }
  hr { border: 0; border-top: 1px solid var(--line); margin: 36px 0; }
  .diagram { margin: 18px 0; padding: 16px; border: 1px solid var(--line); border-radius: 8px; background: #fff; overflow-x: auto; text-align: center; }
  .diagram svg { max-width: 100%; height: auto; }
  .diagram-error { text-align: left; border-color: #cf1322; }
  .diagram-error b { color: #cf1322; }
  .notice { background: #fffbe6; border: 1px solid #d48806; border-radius: 8px; padding: 12px 16px; margin: 16px 0; }
  @media (max-width: 700px) { section.doc { padding: 4px 16px 20px; } }
  .cover { display: none; }
  body.print .cover { display: block; padding-top: 70mm; }
  body.print .cover h1 { font-size: 52px; border: 0; margin: 0; color: var(--accent); }
  body.print .cover .sub { font-size: 24px; margin: 4px 0 28px; }
  body.print .cover ol { margin-top: 36px; font-size: 17px; line-height: 2; }
  @media print {
    @page { size: A4 portrait; margin: 14mm; }
    @page wide { size: A4 landscape; margin: 12mm; }
    html { scroll-behavior: auto; }
    body { background: #fff; font-size: 13.5px; }
    nav, .notice { display: none; }
    main { max-width: none; padding: 0; }
    section.doc { border: 0; padding: 0; margin: 0; break-before: page; }
    .cover { break-after: page; }
    h1 { margin-top: 0; }
    h1, h2, h3 { break-after: avoid; }
    .diagram { break-inside: avoid; border: 0; padding: 4px 0; overflow: visible; }
    table { display: table; font-size: 12px; }
    thead { display: table-header-group; }
    tr { break-inside: avoid; }
    pre { white-space: pre-wrap; break-inside: avoid; font-size: 11.5px; }
    code { font-size: 11.5px; }
    .sec.own-page { break-before: page; }
    .sec.own-page h2 { margin-top: 0; }
    .wide { page: wide; }
    a { color: inherit; text-decoration: none; }
  }
</style>
</head>
<body>
<nav><strong>LineageGuard</strong>__NAV__</nav>
<main id="main"><p id="status" class="notice">Loading the documents. This page needs an internet connection the first time, to draw the diagrams.</p></main>
<script id="docs" type="application/json">__DOCS__</script>
<script type="module">
const docs = JSON.parse(document.getElementById('docs').textContent);
const main = document.getElementById('main');
const status = document.getElementById('status');
const slug = t => t.toLowerCase().trim().replace(/[^\w\s-]/g, '').replace(/\s/g, '-');

function showRaw(reason) {
  status.textContent = 'Could not load the drawing libraries (' + reason + '). Showing the plain text. Check the internet connection and reload.';
  for (const d of docs) {
    const s = document.createElement('section'); s.className = 'doc'; s.id = d.key;
    const pre = document.createElement('pre'); pre.textContent = d.text; s.appendChild(pre); main.appendChild(s);
  }
}

let marked, mermaid;
try {
  ({ marked } = await import('https://cdn.jsdelivr.net/npm/marked@12.0.2/lib/marked.esm.js'));
  mermaid = (await import('https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs')).default;
} catch (e) { showRaw(e.message); throw e; }

mermaid.initialize({ startOnLoad: false, theme: 'neutral', flowchart: { useMaxWidth: true } });

let n = 0, failed = 0;
for (const d of docs) {
  const s = document.createElement('section'); s.className = 'doc'; s.id = d.key;
  s.innerHTML = marked.parse(d.text);
  for (const h of s.querySelectorAll('h1,h2,h3,h4')) h.id = d.key + '--' + slug(h.textContent);
  for (const a of s.querySelectorAll('a[href]')) {
    const href = a.getAttribute('href');
    const m = href.match(/^(\d\d-[A-Z]+)\.md(?:#(.*))?$/);
    if (m) a.setAttribute('href', '#' + m[1] + (m[2] ? '--' + m[2] : ''));
    else if (href.startsWith('#')) a.setAttribute('href', '#' + d.key + '--' + href.slice(1));
    else { a.target = '_blank'; a.rel = 'noopener'; }
  }
  main.appendChild(s);
  for (const code of s.querySelectorAll('pre > code.language-mermaid')) {
    const src = code.textContent;
    const box = document.createElement('div'); box.className = 'diagram';
    try {
      const { svg } = await mermaid.render('mmd' + (n++), src);
      box.innerHTML = svg;
    } catch (e) {
      failed++;
      box.classList.add('diagram-error');
      const b = document.createElement('b'); b.textContent = 'This diagram could not be drawn: ' + e.message;
      const pre = document.createElement('pre'); pre.textContent = src;
      box.append(b, pre);
      document.querySelectorAll('body > [id^="dmmd"], body > svg[id^="mmd"]').forEach(x => x.remove());
    }
    code.parentElement.replaceWith(box);
  }
}
function layoutForPrint() {
  document.body.classList.add('print');
  const cover = document.createElement('section'); cover.className = 'cover';
  cover.innerHTML = '<h1>LineageGuard</h1><p class="sub">Design pack</p><p>Draft v1 &middot; 12 December 2026 &middot; awaiting approval</p><ol>'
    + docs.map(d => '<li><a href="#' + d.key + '">' + d.title + '</a></li>').join('') + '</ol>';
  main.prepend(cover);
  const box = { pw: 650, ph: 790, lw: 990, lh: 500 };
  for (const s of document.querySelectorAll('section.doc')) {
    let cur = null;
    for (const el of [...s.children]) {
      if (el.tagName === 'H2') { cur = document.createElement('div'); cur.className = 'sec'; s.insertBefore(cur, el); }
      if (el.tagName === 'HR') { el.remove(); continue; }
      if (cur) cur.appendChild(el);
    }
    const uml = s.id === '02-UML';
    for (const d of s.querySelectorAll('.diagram')) {
      const svg = d.querySelector('svg'); if (!svg) continue;
      const w = svg.viewBox.baseVal.width, h = svg.viewBox.baseVal.height;
      const fit = (mw, mh, cap) => Math.min(mw / w, mh / h, cap);
      let scale;
      if (uml) {
        const sp = fit(box.pw, box.ph, 1.25), sl = fit(box.lw, box.lh, 1.25);
        const wide = sl > sp * 1.05; scale = wide ? sl : sp;
        const sec = d.closest('.sec');
        if (sec) { sec.classList.add('own-page'); if (wide) sec.classList.add('wide'); }
      } else {
        scale = fit(box.pw, 740, 1);
      }
      svg.removeAttribute('width'); svg.removeAttribute('height');
      svg.style.maxWidth = 'none'; svg.style.width = (w * scale) + 'px'; svg.style.height = (h * scale) + 'px';
    }
  }
}
if (new URLSearchParams(location.search).has('print')) layoutForPrint();
if (failed) status.textContent = failed + ' diagram(s) could not be drawn. They are marked in red below with their source.';
else status.remove();
if (location.hash) document.getElementById(decodeURIComponent(location.hash.slice(1)))?.scrollIntoView();
</script>
</body>
</html>
"""


def main() -> None:
    docs_dir, out = Path(sys.argv[1]), Path(sys.argv[2])
    docs = [
        {"key": key, "title": title, "text": (docs_dir / f"{key}.md").read_text(encoding="utf-8")}
        for key, title in DOCS
    ]
    nav = "".join(f'<a href="#{d["key"]}">{d["title"]}</a>' for d in docs)
    payload = json.dumps(docs, ensure_ascii=False).replace("</", "<\\/")
    out.write_text(TEMPLATE.replace("__NAV__", nav).replace("__DOCS__", payload), encoding="utf-8")
    print(f"wrote {out} ({out.stat().st_size:,} bytes, {len(docs)} docs)")
    if len(sys.argv) > 3:
        write_pdf(out, Path(sys.argv[3]))


def write_pdf(html: Path, pdf: Path) -> None:
    import pymupdf

    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp) / "raw.pdf"
        subprocess.run(
            [CHROME, "--headless=new", "--disable-gpu", f"--user-data-dir={Path(tmp) / 'profile'}",
             "--no-pdf-header-footer", "--virtual-time-budget=45000",
             f"--print-to-pdf={raw}", html.resolve().as_uri() + "?print=1"],
            check=True, capture_output=True,
        )
        doc = pymupdf.open(raw)
        failed = [i + 1 for i, page in enumerate(doc) if "could not be drawn" in page.get_text()]
        if failed:
            raise SystemExit(f"diagram errors on pages {failed}")
        for i, page in enumerate(doc):
            if i == 0:
                continue
            label = f"LineageGuard design pack  ·  {i + 1} / {len(doc)}"
            width = pymupdf.get_text_length(label, fontsize=8)
            page.insert_text(((page.rect.width - width) / 2, page.rect.height - 18), label,
                             fontsize=8, color=(0.45, 0.45, 0.45))
        doc.set_metadata({"title": "LineageGuard design pack", "author": "", "subject": "PRD, UML, HLD, LLD, strategy"})
        pages = len(doc)
        doc.save(pdf, garbage=3, deflate=True)
        doc.close()
        print(f"wrote {pdf} ({pdf.stat().st_size:,} bytes, {pages} pages)")


if __name__ == "__main__":
    main()
