"""30장: 객체 화면 웹 버전 (표준 라이브러리만 사용).

    python ch30/app.py            # http://localhost:8030/?order=O-17&user=U-KIM
작업용 DB(data/ch30.db)를 새로 만들어 쓰므로 원본 data/amc.db는 바뀌지 않는다.
"""
import html
import shutil
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from nsai.actions import run_action  # noqa: E402
from nsai.facts import DEFAULT_DB, connect  # noqa: E402
from nsai.objectview import order_view  # noqa: E402

DB = ROOT / "data" / "ch30.db"
USERS = {"U-KIM": "김영업 (영업 담당)", "U-PARK": "박본부장 (영업본부장)", "U-LEE": "이물류 (물류)"}
COLOR = {"ALLOW": "#1b7f3b", "HOLD": "#b26a00", "REJECT": "#b3261e"}

CSS = """
body{font-family:'Malgun Gothic',sans-serif;margin:24px;color:#222;background:#f6f7f9}
h1{font-size:20px;margin:0 0 4px} .sub{color:#666;font-size:13px;margin-bottom:16px}
.grid{display:grid;grid-template-columns:1.2fr 1fr;gap:16px}
.card{background:#fff;border:1px solid #ddd;border-radius:8px;padding:14px 16px}
.card h2{font-size:15px;margin:0 0 10px;color:#333}
ul{margin:0;padding-left:18px} li{margin:3px 0;font-size:13px}
.k{color:#666} .badge{display:inline-block;padding:2px 8px;border-radius:10px;color:#fff;font-size:12px}
table{border-collapse:collapse;width:100%;font-size:13px} td{border-top:1px solid #eee;padding:5px 4px;vertical-align:top}
button{padding:5px 10px;border:1px solid #888;border-radius:5px;background:#fff;cursor:pointer}
button:disabled{color:#aaa;border-color:#ddd;cursor:not-allowed} .why{color:#b3261e;font-size:12px}
select{padding:3px}
"""


def tree(items) -> str:
    out = "<ul>"
    for x in items:
        alias = f" <span class='k'>({html.escape(', '.join(x['aliases']))})</span>" if x["aliases"] else ""
        props = " ".join(f"<span class='k'>{html.escape(str(k))}</span>={html.escape(str(v))}"
                         for k, v in x["props"].items())
        out += (f"<li>{x['direction']} <b>{html.escape(x['relation'])}</b> · {html.escape(x['class'])} "
                f"{html.escape(x['id'])} {html.escape(x['name'])}{alias} {props}"
                f"{tree(x['children']) if x.get('children') else ''}</li>")
    return out + "</ul>"


def page(order_id: str, user: str, message: str = "") -> str:
    con = connect(DB)
    v = order_view(con, order_id, user)
    d = v["decision"]
    users = "".join(f"<option value='{u}' {'selected' if u == user else ''}>{n}</option>"
                    for u, n in USERS.items())
    findings = "".join(
        f"<tr><td><span class='badge' style='background:{COLOR[f.verdict.value]}'>{f.verdict.value}</span></td>"
        f"<td>{html.escape(f.rule)}</td><td>{html.escape(f.reason)}</td></tr>" for f in d.findings)
    nexts = "".join(f"<li>{html.escape(a)}</li>" for a in d.next_actions) or "<li>없음</li>"
    acts = "".join(
        f"<tr><td><form method='post' action='/act'><input type='hidden' name='code' value='{a['code']}'>"
        f"<input type='hidden' name='order' value='{order_id}'><input type='hidden' name='user' value='{user}'>"
        f"<button {'disabled' if not a['enabled'] else ''}>{html.escape(a['label'])}</button></form></td>"
        f"<td class='why'>{html.escape('; '.join(a['blocked_by']))}</td></tr>" for a in v["actions"])
    log = "".join(f"<tr><td>#{r[0]}</td><td>{r[1]}</td><td>{html.escape(r[2])}</td><td>{r[3]}</td>"
                  f"<td>{html.escape(r[4])}</td></tr>" for r in v["log"]) or "<tr><td>기록 없음</td></tr>"
    msg = f"<div class='card' style='margin-bottom:12px'>{html.escape(message)}</div>" if message else ""
    return f"""<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><title>주문 {order_id}</title>
<style>{CSS}</style></head><body>
<h1>주문 {html.escape(v['order']['id'])} <span class='badge' style='background:{COLOR[d.verdict.value]}'>{d.verdict.value}</span></h1>
<div class='sub'>{' · '.join(f'{html.escape(str(k))} {html.escape(str(x))}' for k, x in v['order']['props'].items())} · 정책 {d.policy_version}
 · 사용자 <form style='display:inline' method='get'><input type='hidden' name='order' value='{order_id}'>
 <select name='user' onchange='this.form.submit()'>{users}</select></form></div>
{msg}<div class='grid'>
<div class='card'><h2>연결된 객체 (온톨로지 관계 2단계)</h2>{tree(v['links'])}</div>
<div><div class='card'><h2>판단 근거</h2><table>{findings}</table><h2 style='margin-top:12px'>다음 조치</h2><ul>{nexts}</ul></div>
<div class='card' style='margin-top:16px'><h2>가능한 행동</h2><table>{acts}</table></div>
<div class='card' style='margin-top:16px'><h2>실행 기록</h2><table>{log}</table></div></div>
</div></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def _send(self, body: str):
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        q = parse_qs(urlparse(self.path).query)
        self._send(page(q.get("order", ["O-17"])[0], q.get("user", ["U-KIM"])[0]))

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        q = parse_qs(self.rfile.read(n).decode("utf-8"))
        order, user, code = q["order"][0], q["user"][0], q["code"][0]
        r = run_action(connect(DB), code, order, user)
        self._send(page(order, user, f"{r.action} → {r.outcome} {r.detail}"))


def main(port: int = 8030):
    shutil.copy(DEFAULT_DB, DB)
    print(f"http://localhost:{port}/?order=O-17&user=U-KIM  (종료: Ctrl+C)")
    HTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
