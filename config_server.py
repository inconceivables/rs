#!/usr/bin/env python3
"""Local web console for editing config.toml.

Usage:
    uv run config_server.py          # then open http://127.0.0.1:8765
    uv run config_server.py --no-browser

Only binds to 127.0.0.1. Saving rewrites config.toml line by line so comments
and formatting are preserved.
"""
import base64
import io
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.request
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
LOGIN_URL = "https://channels.weixin.qq.com/login.html"
HOME_URL = "https://channels.weixin.qq.com/platform/"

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
  .chip { display:inline-flex; align-items:center; gap:6px; cursor:pointer;
          background:var(--accent-soft); color:#067a3e; border:1px solid #bfe9d1;
          border-radius:20px; padding:4px 8px 4px 12px; font-size:13px; }
  .chip:hover { background:#d3f2e0; border-color:#9edbb9; }
  .chip-rebind { background:transparent; color:#067a3e; border:0; border-radius:50%;
                 padding:0 3px; font-size:14px; line-height:1.1; font-weight:700; }
  .chip-rebind:hover { background:#d3f2e0; color:#067a3e; }
  .chip-del { background:transparent; color:#067a3e; border:0; border-radius:50%;
              padding:0 4px; font-size:16px; line-height:1.1; font-weight:700; }
  .chip-del:hover { background:#d3f2e0; color:var(--danger); }
  .modal { position:fixed; inset:0; background:rgba(20,24,30,.45); display:flex;
           align-items:center; justify-content:center; z-index:100; padding:20px; }
  .modal-box { background:#fff; border-radius:14px; padding:24px 26px; max-width:380px; width:100%;
               box-shadow:0 18px 48px rgba(0,0,0,.18); }
  .modal-box h2 { font-size:17px; margin:0 0 6px; }
  .qr-wrap { display:flex; justify-content:center; margin:16px 0 10px; }
  .qr-wrap img { width:240px; height:240px; border:1px solid var(--line); border-radius:8px; background:#fff; }
  .rb-status { text-align:center; font-size:13px; color:var(--text); min-height:22px; margin:8px 0 16px; }
  .rb-actions { display:flex; justify-content:center; gap:10px; }
  .rb-actions button { padding:8px 16px; font-size:13px; }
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
    <div class="desc">当前目录 caches 下已绑定的账号，多个账号可共用一个窗口与一份配置；<b>点账号名</b>在当前浏览器新开一个标签页打开该账号的视频号后台（自动带入已保存的登录态，无需再扫码），点 <b>⟳</b> 重新扫码绑定（掉线/过期时用），点 <b>×</b> 手动解绑</div>
    <div class="chips" id="accounts"></div>
    <div class="empty" id="accounts-empty" style="display:none">尚未绑定账号：首次启动主程序扫码登录后，点下方按钮刷新即可看到。</div>
    <button class="ghost" id="refresh-accounts" style="margin-top:10px;padding:6px 14px">刷新账号列表</button>
  </div>
  <div id="form">加载中…</div>
  <details><summary>查看最近运行日志</summary><pre id="logs">（暂无日志）</pre></details>
</div>
<div class="modal" id="rebind-modal" style="display:none">
  <div class="modal-box">
    <h2 id="rb-title">重新扫码绑定</h2>
    <div class="sub" id="rb-hint">用微信扫描下方二维码并确认登录；成功后主程序会自动使用新登录态，无需重启。</div>
    <div class="qr-wrap"><img id="rb-qr" alt="登录二维码"></div>
    <div class="rb-status" id="rb-status">加载中…</div>
    <div class="rb-actions">
      <button class="ghost" id="rb-refresh">刷新二维码</button>
      <button class="ghost" id="rb-cancel">取消</button>
    </div>
  </div>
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
    `<span class="chip" data-file="${esc(a.file)}" data-name="${esc(a.name)}" title="点击打开「${esc(a.name)}」的视频号后台（自动带入登录态）">${esc(a.name)}` +
    `<button class="chip-rebind" data-file="${esc(a.file)}" data-name="${esc(a.name)}" title="重新扫码绑定该账号（掉线/过期时使用）">⟳</button>` +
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
  const rebind = ev.target.closest('.chip-rebind');
  if (rebind) { openRebind(rebind.dataset.file, rebind.dataset.name); return; }
  const btn = ev.target.closest('.chip-del');
  if (btn) {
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
    return;
  }
  const chip = ev.target.closest('.chip');
  if (!chip) return;
  const file = chip.dataset.file, name = chip.dataset.name;
    $('#status').textContent = `正在打开「${name}」的视频号后台…`;
  try {
    const r = await fetch('/api/accounts/open', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({file})});
    const d = await r.json();
    if (!d.ok) throw new Error(d.error || '打开失败');
    $('#status').textContent = d.message;
    if (d.mode === 'redirect' && d.url) window.open(d.url, '_blank');
  } catch (e) { $('#status').textContent = '错误：' + e.message; }
});

let rbTimer = null, rbFile = '', rbName = '';
const RB_TEXT = {
  IDLE: '', WAITING_SCAN: '等待微信扫码…',
  SCANNED_WAITING_CONFIRM: '已扫码，请在手机上点「确认登录」…',
  SUCCESS: '绑定成功！主程序会自动加载新登录态，无需重启。',
  EXPIRED: '二维码已过期，请点「刷新二维码」',
  CANCELLED: '已取消', NO_ACCOUNT: '该微信未开通视频号，请换一个微信扫码',
  TIMEOUT: '等待超时，请点「刷新二维码」'
};
async function openRebind(file, name) {
  rbFile = file; rbName = name;
  $('#rb-title').textContent = `重新扫码绑定：${name}`;
  $('#rb-hint').textContent = '用微信扫描下方二维码并确认登录；成功后主程序会自动使用新登录态，无需重启。';
  $('#rb-status').textContent = '正在生成二维码…';
  $('#rebind-modal').style.display = 'flex';
  try {
    const r = await fetch('/api/accounts/rebind/start', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({file})});
    const d = await r.json();
    if (!d.ok && !d.status) throw new Error(d.error || '生成失败');
    $('#rb-qr').src = '/api/accounts/rebind/qrcode?t=' + Date.now();
    $('#rb-status').textContent = RB_TEXT[d.status] || d.error || d.status;
    startRebindPoll();
  } catch (e) { $('#rb-status').textContent = '错误：' + e.message; }
}
function startRebindPoll() {
  clearInterval(rbTimer);
  rbTimer = setInterval(async () => {
    try {
      const d = await (await fetch('/api/accounts/rebind/status')).json();
      $('#rb-status').textContent = RB_TEXT[d.status] || d.error || d.status;
      if (d.status === 'SUCCESS') {
        clearInterval(rbTimer);
        $('#rb-hint').textContent = `已更新为「${d.nickname || rbName}」的登录凭据；主程序会自动应用，无需重启。`;
        loadAccounts();
        $('#status').textContent = `账号「${d.nickname || rbName}」重新绑定成功，已自动生效`;
      } else if (['EXPIRED','CANCELLED','NO_ACCOUNT','TIMEOUT','IDLE'].includes(d.status)) {
        clearInterval(rbTimer);
      }
    } catch (e) {}
  }, 2000);
}
$('#rb-refresh').onclick = async () => {
  clearInterval(rbTimer);
  await fetch('/api/accounts/rebind/cancel', {method:'POST'});
  openRebind(rbFile, rbName);
};
$('#rb-cancel').onclick = async () => {
  clearInterval(rbTimer);
  await fetch('/api/accounts/rebind/cancel', {method:'POST'});
  $('#rebind-modal').style.display = 'none';
  $('#status').textContent = `已取消重新绑定 ${rbName}`;
};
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


# --- Rebind an existing account via QR code inside the web console ---
_REBIND_LOCK = threading.Lock()
_REBIND_SESSION = None
_REBIND_TTL = 240


def _safe_cache_path(filename):
    if not isinstance(filename, str) or not filename.endswith(".json") or "/" in filename or "\\" in filename:
        raise ValueError("invalid account file")
    cache_root = CACHE_DIR.resolve()
    target = (cache_root / filename).resolve()
    if target.parent != cache_root or not target.is_file():
        raise FileNotFoundError("account file not found")
    return target


def _session_public(session):
    if not session:
        return {"status": "IDLE"}
    return {
        "status": session["status"],
        "error": session.get("error", ""),
        "file": session["file"],
        "nickname": session.get("nickname", ""),
        "url": session.get("url", ""),
    }


def _restore_backup(session):
    backup_path = session.get("backup_path")
    target = session.get("target")
    if backup_path and target and backup_path.is_file():
        try:
            target.write_bytes(backup_path.read_bytes())
        except Exception as exc:
            print("Rebind backup restore failed:", exc, flush=True)
    if backup_path and backup_path.is_file():
        try:
            backup_path.unlink()
        except Exception:
            pass


def _finish_rebind(session, status, error=""):
    global _REBIND_SESSION
    with _REBIND_LOCK:
        if _REBIND_SESSION is not session:
            return
        if status == "SUCCESS":
            backup_path = session.get("backup_path")
            if backup_path and backup_path.is_file():
                try:
                    backup_path.unlink()
                except Exception:
                    pass
        else:
            _restore_backup(session)
        session["status"] = status
        session["error"] = error


def _rebind_worker(session, client):
    from wx_video_sdk.api_fields import WxVApiFields
    from wx_video_sdk.cache import CacheHandler

    started = time.time()
    while True:
        with _REBIND_LOCK:
            if _REBIND_SESSION is not session or session["status"] in ("CANCELLED", "SUCCESS"):
                return
        if time.time() - started > _REBIND_TTL:
            _finish_rebind(session, "TIMEOUT", "等待超时，请刷新二维码")
            return
        try:
            data, res = client.request(
                WxVApiFields.Auth.auth_login_status,
                ext_data={"token": session["token"]},
                ext_params={"token": session["token"]},
                use_params=True,
            )
            state = (data.get("status"), data.get("acctStatus"))
            if state == (1, 1):
                client.cookie = res.cookies.get_dict()
                client.res_cookies = res.cookies
                target = session["target"]
                # Start from a clean cache file so auth_data and cookies are both refreshed.
                if target.exists():
                    target.unlink()
                client.cache_handler = CacheHandler(str(target))
                client._fetch_and_save_auth_data()
                with _REBIND_LOCK:
                    if _REBIND_SESSION is session:
                        session["nickname"] = client.nick_name
                _finish_rebind(session, "SUCCESS")
                print(f"Rebind succeeded: {session['file']} -> {client.nick_name}", flush=True)
                return
            terminal = {(4, 0): "EXPIRED", (3, 0): "CANCELLED", (5, 2): "NO_ACCOUNT"}
            if state in terminal:
                _finish_rebind(session, terminal[state], "请刷新二维码重试")
                return
            with _REBIND_LOCK:
                if _REBIND_SESSION is session:
                    session["status"] = "SCANNED_WAITING_CONFIRM" if state == (5, 1) else "WAITING_SCAN"
        except Exception as exc:
            print("Rebind poll error:", exc, flush=True)
        time.sleep(2)


def start_rebind(filename):
    global _REBIND_SESSION
    target = _safe_cache_path(filename)
    with _REBIND_LOCK:
        now = time.time()
        if _REBIND_SESSION:
            prev_status = _REBIND_SESSION["status"]
            if prev_status not in ("SUCCESS", "EXPIRED", "CANCELLED", "NO_ACCOUNT", "TIMEOUT"):
                if now - _REBIND_SESSION["started_at"] < _REBIND_TTL:
                    return _session_public(_REBIND_SESSION)
            _restore_backup(_REBIND_SESSION)

        from qrcode import QRCode
        from wx_video_sdk import WXVideoClient
        from wx_video_sdk.api_fields import WxVApiFields

        backup_path = target.with_name(target.name + ".bak")
        backup_path.write_bytes(target.read_bytes())
        client = WXVideoClient()
        try:
            data, _ = client.request(WxVApiFields.Auth.auth_login_code)
        except Exception:
            backup_path.unlink(missing_ok=True)
            raise
        token = data.get("token")
        if not token:
            backup_path.unlink(missing_ok=True)
            raise RuntimeError("无法获取登录二维码，请稍后重试")
        url = f"https://channels.weixin.qq.com/mobile/confirm_login.html?token={token}"
        qr = QRCode(box_size=10, border=2)
        qr.add_data(url)
        img = qr.make_image(fill_color="black", back_color="white")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        session = {
            "file": target.name,
            "target": target,
            "backup_path": backup_path,
            "token": token,
            "url": url,
            "qr_png": buf.getvalue(),
            "status": "WAITING_SCAN",
            "error": "",
            "started_at": now,
            "nickname": "",
        }
        _REBIND_SESSION = session

    threading.Thread(target=_rebind_worker, args=(session, client), daemon=True).start()
    return _session_public(session)


def cancel_rebind():
    global _REBIND_SESSION
    with _REBIND_LOCK:
        if not _REBIND_SESSION:
            return {"status": "IDLE"}
        _restore_backup(_REBIND_SESSION)
        _REBIND_SESSION["status"] = "CANCELLED"
        return _session_public(_REBIND_SESSION)


# --- Open the Channels web console with the cached login state injected ---
class _CDPClient:
    """Minimal RFC6455 WebSocket client for Chrome DevTools Protocol (stdlib only)."""

    def __init__(self, ws_url):
        from urllib.parse import urlparse
        u = urlparse(ws_url)
        self.sock = socket.create_connection((u.hostname, u.port or 80), timeout=10)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {u.path} HTTP/1.1\r\n"
            f"Host: {u.hostname}:{u.port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("CDP handshake failed")
            buf += chunk
        head, _, self.buf = buf.partition(b"\r\n\r\n")
        if b"101" not in head.split(b"\r\n")[0]:
            raise RuntimeError("CDP upgrade rejected")
        self.msg_id = 0

    def _recv_exact(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("CDP connection closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _send_frame(self, payload, opcode=1):
        data = payload.encode("utf-8") if isinstance(payload, str) else payload
        mask = os.urandom(4)
        n = len(data)
        header = bytearray([0x80 | opcode])
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack("!H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack("!Q", n)
        header += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(bytes(header) + masked)

    def _recv_message(self):
        parts = []
        while True:
            b1, b2 = self._recv_exact(2)
            fin = b1 & 0x80
            opcode = b1 & 0x0F
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._recv_exact(8))[0]
            mask = self._recv_exact(4) if (b2 & 0x80) else None
            payload = self._recv_exact(length)
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 0x9:  # ping
                self._send_frame(payload, opcode=0xA)
                continue
            if opcode == 0x8:
                raise RuntimeError("CDP closed")
            if opcode in (0x1, 0x2, 0x0):
                parts.append(payload)
            if fin and parts:
                return b"".join(parts).decode("utf-8", "replace")

    def call(self, method, params=None):
        self.msg_id += 1
        mid = self.msg_id
        self._send_frame(json.dumps({"id": mid, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self._recv_message())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method}: {msg['error']}")
                return msg.get("result", {})

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


def _find_chromium_browser():
    candidates = []
    if sys.platform == "win32":
        pf = os.environ.get("ProgramFiles", "")
        pf86 = os.environ.get("ProgramFiles(x86)", "")
        local = os.environ.get("LOCALAPPDATA", "")
        candidates += [
            os.path.join(pf86, r"Microsoft\Edge\Application\msedge.exe"),
            os.path.join(pf, r"Microsoft\Edge\Application\msedge.exe"),
            os.path.join(local, r"Microsoft\Edge\Application\msedge.exe"),
            os.path.join(pf, r"Google\Chrome\Application\chrome.exe"),
            os.path.join(pf86, r"Google\Chrome\Application\chrome.exe"),
            os.path.join(local, r"Google\Chrome\Application\chrome.exe"),
        ]
    elif sys.platform == "darwin":
        candidates += [
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            os.path.expanduser("~/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        ]
    for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def _profile_dir(stem):
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", stem) or "default"
    try:
        path = ROOT / "browser_profiles" / safe
        path.mkdir(parents=True, exist_ok=True)
        return path
    except OSError:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        path = Path(base) / "wx_video_sdk_browser_profiles" / safe
        path.mkdir(parents=True, exist_ok=True)
        return path


def _pick_debug_port():
    for port in range(9310, 9410):
        try:
            with socket.socket() as s:
                s.bind(("127.0.0.1", port))
                return port
        except OSError:
            continue
    return 9310


def _cdp_json(url, timeout=2):
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


PORT_FILE = ROOT / ".console_cdp_port"


def _console_profile():
    return _profile_dir("console")


def _get_console_debug_port():
    """Return the CDP port of a live console browser, or None."""
    try:
        port = int(PORT_FILE.read_text(encoding="ascii").strip())
        info = _cdp_json(f"http://127.0.0.1:{port}/json/version", timeout=1)
        if info.get("webSocketDebuggerUrl"):
            return port
    except Exception:
        pass
    return None


def launch_console_browser(url):
    """Open the console in Chrome/Edge with a local CDP channel.

    The console page and the Channels backend then live in the same browser
    instance, so clicking an account only opens a new tab - no second browser
    window and no redirect dance.
    """
    browser = _find_chromium_browser()
    if not browser:
        webbrowser.open(url)
        return None

    port = _get_console_debug_port()
    if port:
        try:
            info = _cdp_json(f"http://127.0.0.1:{port}/json/version", timeout=2)
            ctrl = _CDPClient(info["webSocketDebuggerUrl"])
            try:
                ctrl.call("Target.createTarget", {"url": url})
            finally:
                ctrl.close()
            return port
        except Exception:
            pass

    profile = _console_profile()
    port = _pick_debug_port()
    args = [
        browser,
        f"--remote-debugging-port={port}",
        "--remote-allow-origins=*",
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-features=Translate",
        url,
    ]
    try:
        subprocess.Popen(
            args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            close_fds=True,
        )
    except Exception:
        webbrowser.open(url)
        return None

    deadline = time.time() + 12
    while time.time() < deadline:
        active = profile / "DevToolsActivePort"
        if active.is_file():
            try:
                lines = active.read_text().splitlines()
                if lines and lines[0].strip().isdigit():
                    port = int(lines[0].strip())
            except Exception:
                pass
        try:
            info = _cdp_json(f"http://127.0.0.1:{port}/json/version", timeout=1)
            if info.get("webSocketDebuggerUrl"):
                PORT_FILE.write_text(str(port), encoding="ascii")
                return port
        except Exception:
            pass
        time.sleep(0.3)

    webbrowser.open(url)
    return None


def _cookies_from_cache(filename):
    target = _safe_cache_path(filename)
    try:
        cache = json.loads(target.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError("读取账号缓存失败，请点 ⟳ 重新扫码绑定") from exc
    cookies_text = ""
    for rec in (cache.get("_default") or {}).values():
        if isinstance(rec, dict) and rec.get("name") == "self" and rec.get("CACHE_COOKIES"):
            cookies_text = str(rec["CACHE_COOKIES"])
            break
    pairs = []
    for part in cookies_text.split(";"):
        if "=" in part:
            k, v = part.strip().split("=", 1)
            if k and v:
                pairs.append((k, v))
    if not any(k == "sessionid" for k, _ in pairs):
        raise RuntimeError("该账号没有可用的登录 Cookie，请先点 ⟳ 重新扫码绑定")
    return target, pairs


def open_account_in_browser(filename):
    """Open the Channels backend in a new tab of the console's browser.

    Injects this account's cached cookies into the same browser profile that is
    showing the console, then creates and activates a new tab. No second browser
    process is started. Cookies never appear in the web page or logs.
    """
    target, pairs = _cookies_from_cache(filename)
    port = _get_console_debug_port()
    fallback = {
        "ok": True,
        "mode": "redirect",
        "url": HOME_URL,
        "message": "已在新标签页打开视频号后台；若显示扫码，请在该浏览器扫码一次",
    }
    if not port:
        return fallback
    try:
        pages = _cdp_json(f"http://127.0.0.1:{port}/json/list", timeout=2)
        page = next(
            (p for p in pages if p.get("type") == "page" and f"127.0.0.1:{PORT}" in (p.get("url") or "")),
            None,
        )
        if not page:
            page = next((p for p in pages if p.get("type") == "page"), None)
        if not page:
            raise RuntimeError("no browser tab available")
        cdp = _CDPClient(page["webSocketDebuggerUrl"])
        try:
            cdp.call("Network.enable")
            cdp.call("Network.setCookies", {
                "cookies": [
                    {
                        "name": k,
                        "value": v,
                        "domain": ".weixin.qq.com",
                        "path": "/",
                        "secure": True,
                        "httpOnly": False,
                        "sameSite": "None",
                    }
                    for k, v in pairs
                ]
            })
        finally:
            cdp.close()

        info = _cdp_json(f"http://127.0.0.1:{port}/json/version", timeout=2)
        ctrl = _CDPClient(info["webSocketDebuggerUrl"])
        try:
            # Cookies are shared across tabs in one browser profile; close any
            # earlier Channels backend tab so switching accounts never mixes them.
            for p in pages:
                if p.get("type") == "page" and "channels.weixin.qq.com/platform" in (p.get("url") or ""):
                    try:
                        ctrl.call("Target.closeTarget", {"targetId": p["id"]})
                    except Exception:
                        pass
            res = ctrl.call("Target.createTarget", {"url": HOME_URL})
            ctrl.call("Target.activateTarget", {"targetId": res["targetId"]})
        finally:
            ctrl.close()
    except Exception as exc:
        print("Open account tab error:", exc, flush=True)
        return fallback

    return {
        "ok": True,
        "mode": "auto",
        "message": f"已在当前浏览器新开标签页打开「{target.stem}」的视频号后台，无需扫码",
    }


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
        elif self.path == "/api/accounts/rebind/status":
            with _REBIND_LOCK:
                self.reply(200, json.dumps(_session_public(_REBIND_SESSION), ensure_ascii=False))
        elif self.path.startswith("/api/accounts/rebind/qrcode"):
            with _REBIND_LOCK:
                png = _REBIND_SESSION.get("qr_png") if _REBIND_SESSION else None
            if png:
                self.reply(200, png, "image/png")
            else:
                self.reply(404, json.dumps({"error": "no active qrcode"}))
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
        elif self.path == "/api/accounts/open":
            try:
                self.reply(200, json.dumps(open_account_in_browser(body.get("file") or ""), ensure_ascii=False))
            except Exception as exc:
                self.reply(400, json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        elif self.path == "/api/accounts/rebind/start":
            try:
                self.reply(200, json.dumps(start_rebind(body.get("file") or ""), ensure_ascii=False))
            except Exception as exc:
                self.reply(400, json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        elif self.path == "/api/accounts/rebind/cancel":
            self.reply(200, json.dumps(cancel_rebind(), ensure_ascii=False))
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
            launch_console_browser(url)
        except Exception:
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")


if __name__ == "__main__":
    main()
