#!/usr/bin/env python3
"""Local web console for editing config.toml.

Usage:
    uv run config_server.py          # then open http://127.0.0.1:8765
    uv run config_server.py --no-browser

Only binds to 127.0.0.1. Saving rewrites config.toml line by line so comments
and formatting are preserved.
"""
import json
import re
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    import toml
except ImportError:
    print("Missing dependency 'toml'. Run `uv sync` in this project first.")
    sys.exit(1)

# In PyInstaller onefile mode __file__ points to the temp extraction dir,
# so use the directory of the executable to find config.toml / logs.
if getattr(sys, "frozen", False):
    ROOT = Path(sys.executable).resolve().parent
else:
    ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.toml"
LOG_DIR = ROOT / "logs"
CACHE_DIR = ROOT / "caches"
PORT = 8765
HOST = "127.0.0.1"

# section -> key -> (type, label, hint)
FIELDS = {
    "run_config": {
        "run_delay": ("int", "运行延迟间隔（秒）", "值越小处理越快，不建议小于 1"),
        "create_video_report_days": ("int", "数据报告天数范围", "按视频创建时间，0 表示不处理"),
        "heartbeat_interval": ("int", "心跳检查间隔（秒）", "检查会话状态"),
        "verbose_logging": ("int", "详细日志", "0 关闭 / 1 开启"),
    },
    "auto_video_visible": {
        "visible_target": ("int", "视频可见性管理", "0 关闭（默认）/ 1 开启（高播放量视频自动隐藏）"),
        "auto_video_visible_days": ("int", "处理最近几天的视频", "按视频创建时间，0 表示不处理"),
        "max_video_count": ("int", "播放量阈值", "超过该值且满足天数条件才处理"),
        "video_visible_type": ("int", "目标可见性", "1 所有人可见 / 3 仅自己可见"),
        "task_interval": ("int", "任务间隔（秒）", ""),
    },
    "auto_send_comment": {
        "comment_target": ("int", "评论自动回复", "0 关闭 / 1 开启"),
        "self_comment_target": ("int", "回复自己的评论", "0 关闭 / 1 开启"),
        "auto_send_comment_days": ("int", "处理最近几天的评论", "0 表示不处理"),
        "auto_send_comment_text": ("str", "默认/兜底回复内容", "随机回复为空时使用"),
        "random_replies": ("str", "自动回复内容（重点）", "多条用英文分号 ; 分隔，随机选一条"),
        "trigger_keywords": ("list", "评论触发关键词（重点）", "留空 = 回复所有评论；填了则仅回复内容包含任一关键词的评论。多个词用英文逗号分隔，不区分大小写"),
        "task_interval": ("int", "任务间隔（秒）", "建议 10~30 秒；过小会触发平台限流（-360 操作过于频繁）；保存后自动生效"),
    },
    "auto_send_private_msg": {
        "private_msg_target": ("int", "私信自动回复", "0 关闭 / 1 开启"),
        "private_img_target": ("int", "发送图片", "0 关闭 / 1 开启"),
        "auto_send_msg_days": ("int", "处理最近几天的私信", "0 表示不处理"),
        "auto_send_private_msg": ("str", "默认/兜底私信内容", "随机回复为空时使用"),
        "auto_send_img_path": ("str", "图片文件路径", "相对当前运行目录"),
        "task_interval": ("int", "任务间隔（秒）", "每轮检查间隔，保存后自动生效"),
        "random_replies": ("str", "私信回复内容", "多条用英文分号 ; 分隔，随机选一条"),
        "trigger_keywords": ("list", "触发关键词", "默认留空 = 回复所有新私信；填了则仅回含任一关键词的，多个词用英文逗号分隔"),
    },
    "data_export": {
        "export_target": ("int", "数据导出", "0 关闭 / 1 开启"),
        "export_interval": ("int", "导出间隔（秒）", "默认 3600 秒"),
        "export_path": ("str", "导出目录", "报告和 CSV 的输出路径"),
        "export_csv": ("int", "导出 CSV", "0 关闭 / 1 开启"),
    },
}

SECTION_TITLES = {
    "run_config": "基础运行",
    "auto_video_visible": "视频可见性管理",
    "auto_send_comment": "评论自动回复",
    "auto_send_private_msg": "私信自动回复",
    "data_export": "数据导出",
}

PAGE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>微信视频号助手 · 配置台</title>
<style>
  :root { --bg:#f5f6f8; --card:#fff; --line:#e6e8ec; --text:#1f2329; --muted:#8a9099;
          --accent:#07c160; --accent-soft:#e8f8ef; --danger:#fa5151; }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:var(--text);
         font:14px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif; }
  .wrap { max-width:960px; margin:0 auto; padding:28px 20px 100px; }
  header { display:flex; align-items:baseline; gap:12px; flex-wrap:wrap; margin-bottom:6px; }
  h1 { font-size:22px; margin:0; }
  .sub { color:var(--muted); font-size:13px; }
  .path { background:#eef0f3; border-radius:5px; padding:1px 7px; font-family:ui-monospace,Menlo,monospace; font-size:12px; }
  .notice { background:#fff8e6; border:1px solid #f5dfa5; color:#8a6a1f; border-radius:8px;
            padding:10px 14px; margin:16px 0 20px; font-size:13px; }
  .card { background:var(--card); border:1px solid var(--line); border-radius:12px; padding:18px 20px; margin-bottom:16px; }
  .card h2 { font-size:16px; margin:0 0 4px; }
  .card .desc { color:var(--muted); font-size:12px; margin-bottom:14px; }
  .grid { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:14px 20px; }
  @media (max-width:700px){ .grid { grid-template-columns:1fr; } }
  .field label { display:block; font-weight:600; font-size:13px; margin-bottom:5px; }
  .field .hint { color:var(--muted); font-size:12px; margin-top:4px; }
  input, textarea, select { width:100%; border:1px solid var(--line); border-radius:7px; padding:8px 10px;
      font:inherit; color:var(--text); background:#fff; outline:none; transition:border-color .15s; }
  input:focus, textarea:focus, select:focus { border-color:var(--accent); }
  textarea { min-height:76px; resize:vertical; }
  .bar { position:fixed; left:0; right:0; bottom:0; background:rgba(255,255,255,.94);
         border-top:1px solid var(--line); backdrop-filter:blur(8px); padding:12px 20px; }
  .bar-in { max-width:960px; margin:0 auto; display:flex; align-items:center; gap:12px; }
  .bar .status { flex:1; color:var(--muted); font-size:13px; }
  button { border:0; border-radius:8px; padding:10px 22px; font:inherit; font-weight:600; cursor:pointer; }
  .primary { background:var(--accent); color:#fff; }
  .primary:hover { background:#06ad56; }
  .ghost { background:#eef0f3; color:var(--text); }
  .ghost:hover { background:#e3e6ea; }
  .chips { display:flex; flex-wrap:wrap; gap:8px; margin:10px 0 4px; }
  .chip { display:inline-flex; align-items:center; gap:6px;
          background:var(--accent-soft); color:#067a3e; border:1px solid #bfe9d1;
          border-radius:20px; padding:4px 8px 4px 12px; font-size:13px; }
  .chip-del { background:transparent; color:#067a3e; border:0; border-radius:50%;
              padding:0 4px; font-size:16px; line-height:1.1; font-weight:700; }
  .chip-del:hover { background:#d3f2e0; color:var(--danger); }
  .empty { color:var(--muted); font-size:13px; }
  details { margin-top:10px; }
  summary { cursor:pointer; color:var(--muted); font-size:13px; }
  pre { background:#f7f8fa; border:1px solid var(--line); border-radius:8px; padding:12px;
        font:12px/1.5 ui-monospace,Menlo,monospace; white-space:pre-wrap; max-height:220px; overflow:auto; }
</style>
</head>
<body>
<div class="wrap">
  <header><h1>微信视频号助手 · 配置台</h1><span class="sub">可视化编辑自动回复与任务参数</span></header>
  <div class="sub">配置文件：<span class="path" id="cfgpath">config.toml</span></div>
  <div class="notice">保存后写入 config.toml；<strong>同一份配置对当前目录下所有账号同时生效</strong>，正在运行的主程序会在 1 秒内<strong>自动加载新配置</strong>（无需重启、无需重新扫码）。修改不会自动发送任何消息。</div>
  <div class="card">
    <h2>关联账号 <span class="sub" id="acccount">…</span></h2>
    <div class="desc">当前目录 caches 下已绑定的账号，多个账号可共用一个窗口与一份配置；点账号右侧 × 可手动解绑</div>
    <div class="chips" id="accounts"></div>
    <div class="empty" id="accounts-empty" style="display:none">尚未绑定账号：首次启动主程序扫码登录后，点下方按钮刷新即可看到。</div>
    <button class="ghost" id="refresh-accounts" style="margin-top:10px;padding:6px 14px">刷新账号列表</button>
  </div>
  <div id="form">加载中…</div>
  <details><summary>查看最近运行日志</summary><pre id="logs">（暂无日志）</pre></details>
</div>
<div class="bar"><div class="bar-in">
  <span class="status" id="status">就绪</span>
  <button class="ghost" id="reload">重新读取</button>
  <button class="primary" id="save">保存配置</button>
</div></div>
<script>
let META = {}, VALUES = {}, ACC_COUNT = 0;
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));

function render() {
  const host = $('#form');
  host.innerHTML = Object.keys(META).map(sec => {
    const fields = META[sec];
    const items = Object.keys(fields).map(key => {
      const [type, label, hint] = fields[key];
      const v = (VALUES[sec] || {})[key];
      let control;
      if (type === 'int') {
        const isSwitch = /^(0|1)$/.test(String(v)) && /(target|logging|csv)$/.test(key);
        control = isSwitch
          ? `<select data-k="${key}" data-t="int"><option value="0"${v==0?' selected':''}>关闭 (0)</option><option value="1"${v==1?' selected':''}>开启 (1)</option></select>`
          : `<input type="number" data-k="${key}" data-t="int" value="${esc(v ?? '')}">`;
      } else if (type === 'list') {
        control = `<input data-k="${key}" data-t="list" value="${esc((v||[]).join(', '))}" placeholder="例如：666, 链接">`;
      } else {
        const long = key.includes('replies') || key.includes('_msg');
        control = long ? `<textarea data-k="${key}" data-t="str">${esc(v ?? '')}</textarea>`
                       : `<input data-k="${key}" data-t="str" value="${esc(v ?? '')}">`;
      }
      return `<div class="field"><label>${esc(label)} <span class="hint" style="font-weight:400">(${esc(key)})</span></label>${control}${hint?`<div class="hint">${esc(hint)}</div>`:''}</div>`;
    }).join('');
    return `<section class="card" data-sec="${sec}"><h2>${esc(SECTIONS[sec]||sec)}</h2><div class="desc">[${esc(sec)}]</div><div class="grid">${items}</div></section>`;
  }).join('');
}
const SECTIONS = __SECTIONS__;

async function load() {
  const r = await fetch('/api/config'); const d = await r.json();
  META = d.fields; VALUES = d.values; $('#cfgpath').textContent = d.path;
  render(); $('#status').textContent = '已读取当前配置';
}
function renderAccounts(list) {
  ACC_COUNT = list.length;
  $('#acccount').textContent = `(${ACC_COUNT})`;
  $('#accounts').innerHTML = list.map(a =>
    `<span class="chip" title="${esc(a.file)}">${esc(a.name)}` +
    `<button class="chip-del" data-file="${esc(a.file)}" data-name="${esc(a.name)}" title="解绑并删除本地登录凭据">×</button></span>`
  ).join('');
  $('#accounts-empty').style.display = ACC_COUNT ? 'none' : 'block';
}
async function loadAccounts() {
  try {
    const r = await fetch('/api/accounts'); const d = await r.json();
    renderAccounts(d.accounts || []);
  } catch (e) { $('#acccount').textContent = '(读取失败)'; }
}
$('#accounts').addEventListener('click', async (ev) => {
  const btn = ev.target.closest('.chip-del');
  if (!btn) return;
  const file = btn.dataset.file, name = btn.dataset.name;
  if (!confirm(`确定解绑账号「${name}」吗？\n将删除 caches/${file}（本地登录凭据），下次需要重新扫码登录。\n正在运行的程序不受影响，重启后不再加载该账号。`)) return;
  $('#status').textContent = `正在解绑 ${name}…`;
  try {
    const r = await fetch('/api/accounts/delete', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({file})});
    const d = await r.json();
    if (!d.ok) throw new Error(d.error || '解绑失败');
    renderAccounts(d.accounts || []);
    $('#status').textContent = `已解绑 ${name}，剩余 ${ACC_COUNT} 个账号`;
  } catch (e) { $('#status').textContent = '错误：' + e.message; }
});
function collect() {
  const out = {};
  document.querySelectorAll('section[data-sec]').forEach(sec => {
    const s = sec.dataset.sec; out[s] = {};
    sec.querySelectorAll('[data-k]').forEach(el => {
      const k = el.dataset.k, t = el.dataset.t;
      if (t === 'int') out[s][k] = Number(el.value);
      else if (t === 'list') out[s][k] = el.value.split(',').map(x => x.trim()).filter(Boolean);
      else out[s][k] = el.value;
    });
  });
  return out;
}
$('#save').onclick = async () => {
  $('#status').textContent = '保存中…';
  try {
    const r = await fetch('/api/config', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({values:collect()})});
    const d = await r.json();
    if (!d.ok) throw new Error(d.error || '保存失败');
    $('#status').textContent = `已保存 ${d.changed} 项，运行中的主程序会自动应用` + (ACC_COUNT ? `（作用于 ${ACC_COUNT} 个账号）` : '');
    VALUES = collect();
  } catch (e) { $('#status').textContent = '错误：' + e.message; }
};
$('#reload').onclick = load;
$('#refresh-accounts').onclick = loadAccounts;
fetch('/api/logs').then(r=>r.json()).then(d=>{ if(d.logs) $('#logs').textContent = d.logs.join(''); });
load(); loadAccounts();
</script>
</body>
</html>
""".replace("__SECTIONS__", json.dumps(SECTION_TITLES, ensure_ascii=False))


def list_accounts():
    """List bound account nicknames only - never expose cookies or uin."""
    accounts = []
    if not CACHE_DIR.exists():
        return accounts
    for path in sorted(CACHE_DIR.glob("*.json")):
        nickname = ""
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            for record in (data.get("_default") or {}).values():
                auth = record.get("CACHE_AUTH") if isinstance(record, dict) else None
                if isinstance(auth, dict) and auth.get("nick_name"):
                    nickname = str(auth["nick_name"])
                    break
        except Exception:
            pass
        accounts.append({"name": nickname or path.stem, "file": path.name})
    return accounts


def delete_account(filename):
    """Unbind one account by removing its cached login credentials."""
    if not isinstance(filename, str) or not filename.endswith(".json") or "/" in filename or "\\" in filename:
        raise ValueError("invalid account file")
    cache_root = CACHE_DIR.resolve()
    target = (cache_root / filename).resolve()
    if target.parent != cache_root or not target.is_file():
        raise FileNotFoundError("account file not found")
    target.unlink()
    return True


def serialize(ftype, value):
    if ftype == "int":
        if isinstance(value, bool):
            value = int(value)
        return str(int(value))
    if ftype == "list":
        if not isinstance(value, list):
            raise ValueError("expected a list")
        return "[" + ", ".join(json.dumps(str(x), ensure_ascii=False) for x in value) + "]"
    return json.dumps(str(value), ensure_ascii=False)


def save_config(values):
    lines = CONFIG_PATH.read_text(encoding="utf-8").splitlines()
    section, out, changed = None, [], 0
    for line in lines:
        m = re.match(r"^\[([^\]]+)\]\s*$", line)
        if m:
            section = m.group(1)
            out.append(line)
            continue
        kv = re.match(r"^(\s*)([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$", line)
        if kv and section in FIELDS and kv.group(2) in (values.get(section) or {}):
            key = kv.group(2)
            ftype = FIELDS[section][key][0]
            value = serialize(ftype, values[section][key])
            out.append(f"{kv.group(1)}{key} = {value}")
            changed += 1
        else:
            out.append(line)
    CONFIG_PATH.write_text("\n".join(out) + "\n", encoding="utf-8")
    return changed


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def reply(self, code, body, ctype="application/json; charset=utf-8"):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/":
            self.reply(200, PAGE, "text/html; charset=utf-8")
        elif self.path == "/api/config":
            payload = {"fields": FIELDS, "values": toml.load(CONFIG_PATH), "path": str(CONFIG_PATH)}
            self.reply(200, json.dumps(payload, ensure_ascii=False))
        elif self.path == "/api/accounts":
            self.reply(200, json.dumps({"accounts": list_accounts()}, ensure_ascii=False))
        elif self.path == "/api/logs":
            logs = []
            files = sorted(LOG_DIR.glob("*.log"), key=lambda p: p.stat().st_mtime) if LOG_DIR.exists() else []
            if files:
                logs = files[-1].read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)[-40:]
            self.reply(200, json.dumps({"logs": logs}, ensure_ascii=False))
        else:
            self.reply(404, json.dumps({"error": "not found"}))

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        except Exception as exc:
            self.reply(400, json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
            return
        if self.path == "/api/config":
            try:
                values = body.get("values") or {}
                changed = save_config(values)
                self.reply(200, json.dumps({"ok": True, "changed": changed}))
            except Exception as exc:
                self.reply(400, json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        elif self.path == "/api/accounts/delete":
            try:
                delete_account(body.get("file") or "")
                self.reply(200, json.dumps({"ok": True, "accounts": list_accounts()}, ensure_ascii=False))
            except Exception as exc:
                self.reply(400, json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        else:
            self.reply(404, json.dumps({"error": "not found"}))


def main():
    if not CONFIG_PATH.exists():
        print(f"Config file not found: {CONFIG_PATH}")
        sys.exit(1)
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    url = f"http://{HOST}:{PORT}"
    print(f"配置台已启动：{url}")
    print(f"编辑目标：{CONFIG_PATH}")
    print("按 Ctrl+C 停止")
    if "--no-browser" not in sys.argv:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")


if __name__ == "__main__":
    main()
