#!/usr/bin/env python3
"""Local chat page for the traced answer agent (CHAT_PAGE_PROMPT.md, part 3).

Start Phoenix first, then:  .venv/Scripts/python agent/chat_server.py
Open http://127.0.0.1:8765  (bound to this machine only)

Routes:
  GET  /                 the chat page
  POST /api/ask          {"question": "..."} -> the answer shown on the page
  GET  /page/PG-123      the cleaned page from output/pages_clean.csv
The API key stays in this process; nothing sent to the browser contains it.
"""
import html
import json
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import chat_agent  # noqa: E402

HOST, PORT = "127.0.0.1", 8765

PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Notion AI answers: chat</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
 body{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;margin:0;background:#f6f6f4;color:#1f1f1f}
 header{background:#fff;border-bottom:1px solid #ddd;padding:14px 24px}
 header h1{font-size:18px;margin:0} header p{margin:4px 0 0;color:#666;font-size:13px}
 main{max-width:860px;margin:0 auto;padding:20px 24px}
 form{display:flex;gap:8px;margin-bottom:20px}
 textarea{flex:1;font:inherit;padding:10px;border:1px solid #bbb;border-radius:6px;resize:vertical;min-height:44px}
 button{font:inherit;padding:0 18px;border:0;border-radius:6px;background:#2f5fd0;color:#fff;cursor:pointer}
 button:disabled{background:#999;cursor:wait}
 .card{background:#fff;border:1px solid #ddd;border-radius:8px;padding:14px 16px;margin-bottom:14px}
 .q{font-weight:600;white-space:pre-wrap;margin-bottom:8px}
 .reply{white-space:pre-wrap;line-height:1.45;margin:8px 0}
 .meta{font-size:13px;color:#444;margin-top:8px}
 .label{display:inline-block;font-size:12px;font-weight:600;padding:2px 8px;border-radius:10px;margin-right:6px}
 .answered{background:#dcf2e1;color:#14612b}.not_found{background:#e8e8e8;color:#333}
 .blocked{background:#fde4cf;color:#8a3b00}.error{background:#fbd5d5;color:#8a1111}.pending{background:#e6ecfa;color:#2f5fd0}
 .cite{border-left:3px solid #2f5fd0;padding:4px 10px;margin:6px 0;font-size:14px}
 .cite .ids{color:#555;font-size:13px} a{color:#2f5fd0}
</style></head><body>
<header><h1>Notion AI answers</h1>
<p>Answers come only from the cleaned workspace pages. Each answer links to its cited page and to its trace in Phoenix.</p></header>
<main>
<form id="f"><textarea id="q" placeholder="Ask a question" required></textarea><button id="b">Ask</button></form>
<div id="out"></div>
</main>
<script>
const out = document.getElementById('out'), f = document.getElementById('f'),
      q = document.getElementById('q'), b = document.getElementById('b');
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text; return e; };
const LABELS = {answered: 'answered', not_found: 'not found', blocked: 'blocked', error: 'error'};
q.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); f.requestSubmit(); } });
f.addEventListener('submit', async e => {
  e.preventDefault();
  const question = q.value;            // sent exactly as typed
  if (!question.trim()) return;
  const card = el('div', 'card');
  card.append(el('div', 'q', question), el('span', 'label pending', 'answering…'));
  out.prepend(card); b.disabled = true; q.value = '';
  try {
    const r = await fetch('/api/ask', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                       body: JSON.stringify({question})});
    const a = await r.json();
    card.replaceChildren(render(a));
  } catch (err) {
    card.replaceChildren(el('div', 'q', question), el('span', 'label error', 'error'),
                         el('div', 'reply', 'Error: the page could not reach the server'));
  } finally { b.disabled = false; q.focus(); }
});
function render(a) {
  const box = el('div');
  box.append(el('div', 'q', a.question_text));
  const lab = el('span', 'label ' + a.status, LABELS[a.status] || a.status);
  box.append(lab);
  if (a.status === 'blocked' || a.status === 'error')
    box.append(el('span', 'meta', (a.status === 'blocked' ? 'blocked by citation check: ' : '') + a.reason));
  box.append(el('div', 'reply', a.reply));
  for (const p of a.cited_pages || []) {
    const c = el('div', 'cite');
    const link = el('a', null, p.page_title); link.href = '/page/' + encodeURIComponent(p.page_id); link.target = '_blank';
    c.append(link, el('div', 'ids', p.page_id + ' · ' + p.workspace + ' · ' + p.page_type +
                                     '  |  sections: ' + p.section_ids.join(', ')));
    box.append(c);
  }
  const m = el('div', 'meta');
  if (a.trace_url) { const t = el('a', null, 'Open trace in Phoenix'); t.href = a.trace_url; t.target = '_blank';
                     m.append(t, document.createTextNode('  ·  trace ' + a.trace_id)); }
  box.append(m);
  return box;
}
</script></body></html>"""


def page_view(page_id):
    p = chat_agent._state["pages"].get(page_id)
    if not p:
        return None
    e = html.escape
    url = p["page_url"] if p["page_url"].startswith("https://") else ""
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{e(p['page_title'])}</title>
<style>body{{font-family:system-ui,"Segoe UI",sans-serif;max-width:760px;margin:24px auto;padding:0 20px;color:#1f1f1f}}
.meta{{color:#555;font-size:14px}} pre{{white-space:pre-wrap;font-family:inherit;line-height:1.5;background:#f6f6f4;padding:14px;border-radius:6px}}</style></head>
<body><h1>{e(p['page_title'])}</h1>
<p class="meta">{e(page_id)} · {e(p['workspace'])} · {e(p['page_type'])} · last edited {e(p['last_edited_at'])}</p>
<p class="meta">Cleaned text from output/pages_clean.csv.{f' Original export URL: <a href="{e(url)}">{e(url)}</a>' if url else ''}</p>
<pre>{e(p['clean_body_markdown'])}</pre></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype):
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            return self._send(200, PAGE, "text/html")
        m = re.fullmatch(r"/page/(PG-\d{3})", self.path)
        if m and (view := page_view(m.group(1))):
            return self._send(200, view, "text/html")
        self._send(404, "Not found", "text/plain")

    def do_POST(self):
        if self.path != "/api/ask":
            return self._send(404, "Not found", "text/plain")
        try:
            n = int(self.headers.get("Content-Length", "0"))
            question = json.loads(self.rfile.read(n).decode("utf-8"))["question"]
            if not isinstance(question, str) or not question.strip() or len(question) > 2000:
                raise ValueError
        except Exception:
            return self._send(400, json.dumps({"error": "send {\"question\": \"...\"}"}), "application/json")
        a = chat_agent.answer(question)  # exactly as typed
        print(f"{a['status']:9}  trace {a['trace_id']}  {question[:70]!r}", flush=True)
        self._send(200, json.dumps(a, ensure_ascii=False), "application/json")

    def log_message(self, *args):  # keep the console to one line per question
        pass


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    chat_agent.setup()
    print(f"Chat page:  http://{HOST}:{PORT}")
    print(f"Phoenix:    {chat_agent.PHOENIX_URL}/projects/{chat_agent._state['project_id']}  "
          f"(project: {chat_agent.PROJECT})", flush=True)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
