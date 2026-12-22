"""
NIC 2.0 — Cross-Platform Desktop Web Console (Windows / macOS / Linux)

Replicates the 3-pane EleshTheme UI (Left Sidebar + Center Chat + Collapsible
Harness Inspector + Command Palette + 7-Tab Settings + Setup Sheet + WhatsApp QR)
over http://127.0.0.1:8787 using stdlib HTTP + Agent + BridgeState + ThreadStore.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional

import httpx

from core.agent import Agent
from core.mac_bridge import BridgeState, build_status_payload
from core.scheduler import RoutineScheduler
from core.setup_wizard import PROVIDER_SPECS, is_placeholder_value, read_env_dict, upsert_env_vars
from Memory.thread_store import ThreadStore
from Skills.md_skills import discover_md_skills, install_md_skill
from Skills.registry import registry

_HTML_PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>NIC 2.0 — Cross-Platform AI Harness</title>
<style>
  :root{
    --bg:#0b0b0f; --bg2:#111118; --bg3:#191923;
    --neon:#00ff88; --neon-dim:#00cc6a; --blue:#5896ff; --purple:#9660ff;
    --text:#ebebf5; --muted:#7e809b; --danger:#ff556e;
    --border:rgba(255,255,255,0.08);
  }
  *{box-sizing:border-box}
  html,body{margin:0;height:100%;background:var(--bg);color:var(--text);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;overflow:hidden}
  .mono{font-family:ui-monospace,SFMono-Regular,"Cascadia Code",Consolas,monospace}
  .app{display:flex;height:100vh;width:100vw}

  /* Sidebar */
  .sidebar{width:236px;min-width:210px;background:var(--bg2);border-right:1px solid var(--border);display:flex;flex-direction:column}
  .sb-head{display:flex;align-items:center;gap:8px;padding:14px;border-bottom:1px solid var(--border)}
  .dot{width:8px;height:8px;border-radius:999px;background:var(--neon);flex:none}
  .dot.warn{background:#f59e0b}.dot.err{background:var(--danger)}
  .sb-title{font-size:14px;font-weight:700;letter-spacing:.04em}
  .icon-btn{background:var(--bg3);color:var(--muted);border:1px solid var(--border);border-radius:7px;padding:5px 8px;cursor:pointer;font-size:12px}
  .icon-btn:hover{color:var(--neon);border-color:rgba(0,255,136,.45)}
  .sb-scroll{flex:1;overflow-y:auto;padding:14px;display:flex;flex-direction:column;gap:18px}
  .sec-lbl{font-size:11px;font-weight:600;color:var(--muted);margin-bottom:6px;text-transform:uppercase;letter-spacing:.05em}
  select,input,textarea{background:var(--bg);color:var(--text);border:1px solid var(--border);border-radius:8px;padding:7px 10px;font-size:12.5px;outline:none}
  select:focus,input:focus,textarea:focus{border-color:rgba(0,255,136,.55)}
  .sb-row{display:flex;align-items:center;justify-content:space-between;padding:6px 8px;border-radius:7px;cursor:pointer;font-size:13px;color:rgba(235,235,245,.85)}
  .sb-row:hover{background:rgba(25,25,35,.65)}
  .sb-row.active{background:var(--bg3);color:var(--text)}
  .sb-row .tag{font-size:10.5px;color:var(--muted)}
  .sb-row.active .tag{color:var(--neon)}
  .thread-row{display:flex;align-items:center;justify-content:space-between;padding:5px 8px;border-radius:6px;cursor:pointer;font-size:12px;color:rgba(235,235,245,.8)}
  .thread-row:hover{background:rgba(25,25,35,.55)}
  .thread-row.active{background:var(--bg3);color:var(--text)}
  .thread-del{display:none;background:none;border:none;color:var(--muted);cursor:pointer;font-size:12px;padding:0 4px}
  .thread-row:hover .thread-del{display:inline}
  .sb-foot{padding:8px;border-top:1px solid var(--border);display:flex;flex-direction:column;gap:2px}

  /* Main Chat */
  .main{flex:1;display:flex;flex-direction:column;min-width:0;position:relative}
  .topbar{display:flex;align-items:center;justify-content:space-between;padding:10px 18px;border-bottom:1px solid var(--border)}
  .top-left{display:flex;align-items:center;gap:8px;font-size:13px}
  .top-right{display:flex;align-items:center;gap:8px}
  .pill-btn{background:var(--bg3);color:var(--muted);border:1px solid var(--border);border-radius:999px;padding:4px 10px;font-size:12px;cursor:pointer}
  .pill-btn.on{background:var(--neon);color:var(--bg);border-color:var(--neon);font-weight:600}
  .chat-scroll{flex:1;overflow-y:auto;padding:20px 24px}
  .chat-inner{max-width:740px;margin:0 auto;display:flex;flex-direction:column;gap:18px}
  .empty{margin-top:12vh;text-align:center;display:flex;flex-direction:column;align-items:center;gap:12px}
  .empty h1{margin:0;font-size:32px;font-weight:700}
  .empty p{margin:0;color:var(--muted);font-size:14px}
  .chips{display:flex;gap:8px;flex-wrap:wrap;justify-content:center;margin-top:8px}
  .chip{background:var(--bg2);border:1px solid var(--border);border-radius:999px;padding:7px 13px;font-size:12px;color:rgba(235,235,245,.88);cursor:pointer;transition:.14s ease-out}
  .chip:hover{border-color:rgba(0,255,136,.5);color:var(--neon)}
  .msg{display:flex;flex-direction:column;gap:6px;max-width:100%}
  .msg.user{align-items:flex-end}
  .bubble-user{background:var(--bg3);padding:10px 14px;border-radius:14px;max-width:80%;white-space:pre-wrap;font-size:14px;line-height:1.45}
  .bubble-bot{padding:4px 6px;font-size:14px;line-height:1.55;white-space:pre-wrap}
  .code-card{background:var(--bg2);border:1px solid var(--border);border-radius:8px;overflow:hidden;margin:6px 0}
  .code-head{background:var(--bg3);padding:6px 10px;display:flex;justify-content:space-between;align-items:center;font-size:11px;color:var(--muted)}
  .code-body{padding:10px;overflow-x:auto;font-size:12px;margin:0;color:var(--text)}
  .tool-chip{display:inline-block;font-size:11px;color:var(--neon-dim);margin-right:8px}
  .meta-row{font-size:11px;color:var(--muted);display:flex;gap:10px;align-items:center}
  .proof-box{background:var(--bg2);border:1px solid var(--border);border-radius:8px;padding:8px 10px;font-size:11.5px;margin-top:4px}

  /* Composer */
  .comp-wrap{max-width:740px;width:100%;margin:0 auto;padding:6px 24px 16px}
  .comp-box{background:var(--bg2);border:1px solid var(--border);border-radius:16px;padding:10px 14px;display:flex;align-items:flex-end;gap:10px}
  .comp-box textarea{flex:1;background:transparent;border:none;padding:4px 0;resize:none;max-height:140px;font-size:14px;line-height:1.4}
  .send-btn{width:30px;height:30px;border-radius:999px;border:none;background:var(--neon);color:var(--bg);font-weight:700;cursor:pointer;font-size:15px}
  .send-btn.stop{background:var(--danger);color:#fff}
  .att-pills{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:6px}
  .att-pill{background:var(--bg3);border:1px solid var(--border);border-radius:999px;padding:3px 9px;font-size:11.5px;display:inline-flex;align-items:center;gap:6px}

  /* Inspector */
  .inspector{width:310px;background:var(--bg2);border-left:1px solid var(--border);padding:14px;overflow-y:auto;display:none;flex-direction:column;gap:14px}
  .inspector.open{display:flex}
  .tile-grid{display:grid;grid-template-columns:1fr 1fr;gap:8px}
  .tile{background:var(--bg3);border:1px solid var(--border);border-radius:10px;padding:9px}
  .tile .k{font-size:10px;color:var(--muted)}
  .tile .v{font-size:15px;font-weight:700;margin-top:2px}
  .card{background:var(--bg);border:1px solid var(--border);border-radius:10px;padding:10px;display:flex;flex-direction:column;gap:8px;transition:.14s ease-out}
  .card:hover{border-color:rgba(0,255,136,.5)}
  .btn-neon{background:var(--neon-dim);color:#04120a;border:none;border-radius:7px;padding:6px 11px;font-weight:600;cursor:pointer;font-size:12px}
  .btn-ghost{background:var(--bg3);color:var(--text);border:1px solid var(--border);border-radius:7px;padding:6px 11px;cursor:pointer;font-size:12px}

  /* Modals */
  .modal-bg{position:fixed;inset:0;background:rgba(0,0,0,.65);display:none;align-items:center;justify-content:center;z-index:50}
  .modal-bg.open{display:flex}
  .modal{background:var(--bg2);border:1px solid rgba(0,255,136,.45);border-radius:14px;box-shadow:0 12px 32px rgba(0,255,136,.15);max-width:94vw;max-height:88vh;overflow:hidden;display:flex;flex-direction:column}
  .palette{width:560px}
  .settings-modal{width:680px;height:520px}
  .setup-modal{width:480px;padding:22px;gap:14px}
  .tab-bar{display:flex;gap:4px;padding:10px 14px;border-bottom:1px solid var(--border);overflow-x:auto}
  .tab-btn{background:transparent;color:var(--muted);border:1px solid transparent;border-radius:7px;padding:5px 10px;font-size:12px;cursor:pointer;white-space:nowrap}
  .tab-btn.active{background:var(--bg3);color:var(--neon);border-color:var(--border)}
  .tab-body{flex:1;overflow-y:auto;padding:16px;display:flex;flex-direction:column;gap:12px}
  .qr-box img{background:#fff;padding:10px;border-radius:10px;max-width:210px}
  table{width:100%;border-collapse:collapse;font-size:12px}
  th,td{padding:6px 8px;border-bottom:1px solid var(--border);text-align:left}
  th{color:var(--neon)}
</style>
</head>
<body>
<div class="app">
  <!-- Left Sidebar -->
  <aside class="sidebar">
    <div class="sb-head">
      <div id="statusDot" class="dot"></div>
      <div class="sb-title mono">NIC 2.0</div>
      <div style="flex:1"></div>
      <button class="icon-btn" title="New Chat (Ctrl+N)" onclick="newThread()">+</button>
    </div>
    <div class="sb-scroll">
      <div>
        <div class="sec-lbl">Provider</div>
        <select id="provSelect" style="width:100%" onchange="setProvider(this.value)"></select>
        <div id="modelLbl" class="mono" style="font-size:11px;color:var(--muted);margin-top:5px"></div>
      </div>
      <div>
        <div class="sec-lbl">Mode</div>
        <div id="modeList"></div>
      </div>
      <div>
        <div class="sec-lbl">Chats</div>
        <div id="threadList"></div>
      </div>
      <div>
        <div class="sec-lbl">Memory</div>
        <div id="memInfo" style="font-size:12px;color:rgba(235,235,245,.8)">0 turns · 0 saved</div>
      </div>
    </div>
    <div class="sb-foot">
      <div class="sb-row" id="inspToggleRow" onclick="toggleInspector()"><span>Tools &amp; Sandbox</span><span class="tag mono">Ctrl+I</span></div>
      <div class="sb-row" onclick="openPalette()"><span>Commands</span><span class="tag mono">Ctrl+K</span></div>
      <div class="sb-row" onclick="openSetup()"><span>API Keys &amp; Setup</span><span class="tag mono"></span></div>
      <div class="sb-row" onclick="openSettings()"><span>Settings</span><span id="tgTag" class="tag mono">Ctrl+,</span></div>
    </div>
  </aside>

  <!-- Center Chat -->
  <section class="main">
    <header class="topbar">
      <div class="top-left">
        <strong id="topProv">gemini</strong>
        <span id="topModel" style="color:var(--muted)"></span>
      </div>
      <div class="top-right">
        <button id="verifyBtn" class="pill-btn" onclick="toggleVerify()" title="Cross-check across models & tools">Verify</button>
        <button class="icon-btn" onclick="openPalette()" title="Command Palette (Ctrl+K)">Search</button>
        <button class="icon-btn" onclick="toggleInspector()" title="Toggle Inspector (Ctrl+I)">Inspector</button>
      </div>
    </header>

    <div id="chatScroll" class="chat-scroll">
      <div id="chatInner" class="chat-inner"></div>
    </div>

    <div class="comp-wrap">
      <div id="attPills" class="att-pills"></div>
      <div class="comp-box">
        <input id="filePicker" type="file" multiple style="display:none" onchange="handleFiles(this.files)"/>
        <button class="icon-btn" title="Attach file path" onclick="document.getElementById('filePicker').click()">+</button>
        <textarea id="composer" rows="1" placeholder="Message NIC 2.0…" onkeydown="composerKey(event)" oninput="autoGrow(this)"></textarea>
        <button id="sendBtn" class="send-btn" onclick="sendChat()">↑</button>
      </div>
    </div>
  </section>

  <!-- Right Harness Inspector -->
  <aside id="inspector" class="inspector">
    <div style="display:flex;align-items:center;justify-content:space-between">
      <span class="mono" style="font-size:12px;font-weight:700;color:var(--neon)">// HARNESS INSPECTOR</span>
      <button class="icon-btn" onclick="toggleInspector()">×</button>
    </div>
    <div class="tile-grid">
      <div class="tile"><div class="k mono">LATENCY</div><div id="tLat" class="v mono" style="color:var(--neon)">—</div></div>
      <div class="tile"><div class="k mono">TOKENS</div><div id="tTok" class="v mono" style="color:var(--blue)">0</div></div>
      <div class="tile"><div class="k mono">SESSION</div><div id="tTurns" class="v mono">0 turns</div></div>
      <div class="tile"><div class="k mono">CHROMA</div><div id="tVec" class="v mono" style="color:var(--purple)">0 vec</div></div>
    </div>
    <div class="sec-lbl">Skill Sandbox</div>
    <div class="card">
      <div class="mono" style="font-size:11.5px">SymPy Solve</div>
      <div style="display:flex;gap:6px">
        <input id="mathExpr" class="mono" value="x**2 - 5*x + 6" style="flex:1"/>
        <button class="btn-neon" onclick="runSkill('calculator',{expression:v('mathExpr'),mode:'solve'})">Solve</button>
      </div>
    </div>
    <div class="card">
      <div class="mono" style="font-size:11.5px">Python Sandbox (No Secrets)</div>
      <input id="pyCode" class="mono" value="print(sum(i*i for i in range(1, 11)))"/>
      <div style="display:flex;justify-content:flex-end">
        <button class="btn-neon" onclick="runSkill('run_python',{code:v('pyCode')})">▶ Run</button>
      </div>
    </div>
    <div id="skillOut" class="card mono" style="display:none;font-size:11.5px;white-space:pre-wrap"></div>
    <div style="display:flex;align-items:center;justify-content:space-between">
      <span class="sec-lbl" style="margin:0">Gateway Bench</span>
      <button class="btn-ghost" onclick="runBench(true)">Sim</button>
    </div>
    <div id="inspBench" style="display:flex;flex-direction:column;gap:5px"></div>
    <div class="sec-lbl">Skills &amp; Trace Export</div>
    <div style="display:flex;gap:6px">
      <input id="skillSrc" class="mono" placeholder="SKILL.md path or URL" style="flex:1"/>
      <button class="btn-ghost" onclick="installSkill()">Install</button>
    </div>
    <button class="btn-ghost" onclick="exportTrace()">Export Proof Trace (.md)</button>
  </aside>
</div>

<!-- Command Palette -->
<div id="paletteBg" class="modal-bg" onclick="if(event.target===this)closeModals()">
  <div class="modal palette">
    <div style="display:flex;align-items:center;gap:8px;padding:12px 14px;border-bottom:1px solid var(--border)">
      <span class="mono" style="color:var(--neon)">&gt;</span>
      <input id="palInput" class="mono" placeholder="Type a command, provider, or task…" style="flex:1;border:none;background:transparent" oninput="renderPalette()" onkeydown="if(event.key==='Enter')runFirstPalette()"/>
      <span class="mono" style="font-size:10px;background:var(--bg3);padding:2px 6px;border-radius:4px;color:var(--muted)">ESC</span>
    </div>
    <div id="palList" style="padding:8px;max-height:340px;overflow-y:auto"></div>
  </div>
</div>

<!-- Setup Modal -->
<div id="setupBg" class="modal-bg" onclick="if(event.target===this)closeModals()">
  <div class="modal setup-modal">
    <div class="mono" style="font-size:16px;font-weight:700;color:var(--neon)">NIC 2.0 // SETUP</div>
    <div class="mono" style="font-size:12px;color:var(--muted)">Pick your AI provider and save your API key locally into .env</div>
    <select id="setupProv" onchange="updateSetupHint()"></select>
    <input id="setupKey" type="password" placeholder="Paste API key"/>
    <div id="setupHint" class="mono" style="font-size:11px;color:var(--muted)"></div>
    <div style="display:flex;justify-content:space-between;margin-top:6px">
      <button class="btn-ghost" onclick="closeModals()">Skip for Now</button>
      <button class="btn-neon" onclick="saveSetup()">Save &amp; Launch</button>
    </div>
  </div>
</div>

<!-- Settings Modal (7 Tabs) -->
<div id="settingsBg" class="modal-bg" onclick="if(event.target===this)closeModals()">
  <div class="modal settings-modal">
    <div class="tab-bar">
      <button class="tab-btn active" onclick="showSettingsTab('providers',this)">Providers &amp; Keys</button>
      <button class="tab-btn" onclick="showSettingsTab('memory',this)">Harness &amp; Memory</button>
      <button class="tab-btn" onclick="showSettingsTab('telegram',this)">Telegram</button>
      <button class="tab-btn" onclick="showSettingsTab('mailwa',this)">Mail &amp; WhatsApp</button>
      <button class="tab-btn" onclick="showSettingsTab('routines',this)">Routines</button>
      <button class="tab-btn" onclick="showSettingsTab('workspace',this)">SOUL &amp; Heartbeat</button>
      <button class="tab-btn" onclick="showSettingsTab('bench',this)">Benchmark</button>
    </div>
    <div id="tabBody" class="tab-body"></div>
  </div>
</div>

<script>
const S = {status:null, threads:[], messages:[], verify:false, generating:false, ctrl:null, files:[], settingsTab:'providers'};
const v = id => document.getElementById(id)?.value || '';

function esc(s){return (s||'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]))}
function autoGrow(el){el.style.height='auto';el.style.height=Math.min(el.scrollHeight,140)+'px'}
async function api(url, opts){
  const r = await fetch(url, opts);
  const d = await r.json();
  if(!r.ok && !d.ok) throw new Error(d.error || r.statusText);
  return d;
}

async function refreshAll(){
  const d = await api('/api/status');
  S.status = d;
  S.threads = d.threads || [];
  renderSidebar();
  renderChat();
}

function renderSidebar(){
  const st = S.status; if(!st) return;
  document.getElementById('topProv').textContent = st.provider;
  document.getElementById('topModel').textContent = st.model ? '· ' + st.model : '';
  document.getElementById('modelLbl').textContent = st.model || '';
  document.getElementById('memInfo').textContent = `${st.session_turns} turns · ${st.vector_chunks} saved`;
  document.getElementById('tTurns').textContent = `${st.session_turns} turns`;
  document.getElementById('tVec').textContent = `${st.vector_chunks} vec`;
  document.getElementById('tgTag').textContent = st.telegram_running ? 'TG ON' : 'Ctrl+,';
  const sel = document.getElementById('provSelect');
  sel.innerHTML = (st.providers_loaded||[]).map(p=>`<option value="${esc(p)}" ${p===st.provider?'selected':''}>${esc(p)}</option>`).join('');

  const modes = [['code','Code'],['reasoning','Reasoning'],['fast','Fast'],['search','Search']];
  document.getElementById('modeList').innerHTML = modes
    .filter(([k])=>st.routing && st.routing[k])
    .map(([k,lbl])=>{
      const target = st.routing[k];
      return `<div class="sb-row ${target===st.provider?'active':''}" onclick="setTask('${k}')"><span>${lbl}</span><span class="tag mono">${esc(target)}</span></div>`;
    }).join('');

  document.getElementById('threadList').innerHTML = (S.threads||[]).map(t=>`
    <div class="thread-row ${t.id===st.active_thread_id?'active':''}" onclick="loadThread('${esc(t.id)}')">
      <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(t.title)}</span>
      <button class="thread-del" onclick="event.stopPropagation();deleteThread('${esc(t.id)}')">×</button>
    </div>`).join('');
}

function renderMarkdown(txt){
  const parts = (txt||'').split(/```/);
  return parts.map((p,i)=>{
    if(i%2===0) return `<div>${esc(p)}</div>`;
    const nl = p.indexOf('\n');
    const lang = nl>-1 ? p.slice(0,nl).trim() : '';
    const code = nl>-1 ? p.slice(nl+1) : p;
    const enc = btoa(unescape(encodeURIComponent(code)));
    return `<div class="code-card"><div class="code-head mono"><span>${esc(lang||'code')}</span><span>${(!lang||lang.includes('py'))?`<button class="btn-neon" style="padding:2px 7px;margin-right:6px" onclick="runCodeB64('${enc}')">▶ Run</button>`:''}<button class="btn-ghost" style="padding:2px 7px" onclick="copyB64('${enc}')">Copy</button></span></div><pre class="code-body mono">${esc(code)}</pre></div>`;
  }).join('');
}
function copyB64(b){navigator.clipboard.writeText(decodeURIComponent(escape(atob(b))))}
function runCodeB64(b){
  if(!document.getElementById('inspector').classList.contains('open')) toggleInspector();
  runSkill('run_python',{code:decodeURIComponent(escape(atob(b)))});
}

function renderChat(){
  const box = document.getElementById('chatInner');
  if(!S.messages.length){
    box.innerHTML = `<div class="empty">
      <h1>NIC 2.0</h1>
      <p>Har Bar Naya · Cross-Platform AI Harness</p>
      <div class="chips">
        <div class="chip" onclick="quickAsk('Check my unread emails and summarize the important ones')">Check unread emails</div>
        <div class="chip" onclick="quickAsk('List my recent WhatsApp chats')">WhatsApp chats</div>
        <div class="chip" onclick="quickAsk('Search the web for latest Python 3.13 features')">Web Search</div>
        <div class="chip" onclick="quickAsk('Run a quick Python check for system info')">Run Python</div>
      </div>
    </div>`;
    return;
  }
  box.innerHTML = S.messages.map(m=>{
    if(m.role==='user') return `<div class="msg user"><div class="bubble-user">${esc(m.text)}</div></div>`;
    const tools = (m.tools||[]).map(t=>`<span class="tool-chip mono">⚙ ${esc(t)}</span>`).join('');
    const proofs = (m.proofs&&m.proofs.length) ? `<div class="proof-box mono">${m.verified?'✓':'!'} Verified (${m.proofs.filter(x=>x.verified).length}/${m.proofs.length})${m.proofs.map(x=>`<div>${x.verified?'✓':'✗'} ${esc(x.kind)}: ${esc(x.label)}</div>`).join('')}</div>` : '';
    const meta = m.pending ? `<span class="mono" style="color:var(--neon-dim)">Thinking…</span>` : `${esc(m.provider||'')} · ${esc(m.model||'')} · ${Math.round(m.latency_ms||0)}ms`;
    return `<div class="msg"><div class="bubble-bot">${renderMarkdown(m.text)}</div><div>${tools}</div>${proofs}<div class="meta-row mono">${meta}</div></div>`;
  }).join('');
  const sc = document.getElementById('chatScroll');
  sc.scrollTop = sc.scrollHeight;
}

function quickAsk(t){document.getElementById('composer').value=t;sendChat()}
function composerKey(e){if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();sendChat()}}

async function sendChat(){
  if(S.generating){ S.ctrl?.abort(); return; }
  const ta = document.getElementById('composer');
  const txt = ta.value.trim();
  if(!txt) return;
  ta.value=''; autoGrow(ta);
  S.messages.push({role:'user',text:txt});
  const bot = {role:'assistant',text:'',pending:true,tools:[],proofs:[]};
  S.messages.push(bot);
  S.generating = true;
  const btn = document.getElementById('sendBtn');
  btn.textContent='■'; btn.classList.add('stop');
  renderChat();
  S.ctrl = new AbortController();
  try{
    const d = await api('/api/chat',{
      method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({message:txt,verify:S.verify}),signal:S.ctrl.signal
    });
    bot.pending=false; bot.text=d.reply; bot.provider=d.provider; bot.model=d.model;
    bot.tools=d.tool_calls||[]; bot.proofs=d.proofs||[]; bot.verified=d.verified; bot.latency_ms=d.latency_ms;
    document.getElementById('tLat').textContent = Math.round(d.latency_ms||0)+'ms';
    document.getElementById('tTok').textContent = (d.input_tokens||0)+(d.output_tokens||0);
    await refreshAll();
  }catch(e){
    bot.pending=false; bot.text = e.name==='AbortError' ? '[Cancelled]' : 'Error: '+e.message;
    renderChat();
  }
  S.generating=false; btn.textContent='↑'; btn.classList.remove('stop');
}

function handleFiles(files){
  const ta = document.getElementById('composer');
  for(const f of files){ ta.value += (ta.value?'\n':'') + f.name; }
  autoGrow(ta);
}
function toggleVerify(){S.verify=!S.verify;document.getElementById('verifyBtn').classList.toggle('on',S.verify)}
function toggleInspector(){
  document.getElementById('inspector').classList.toggle('open');
  document.getElementById('inspToggleRow').classList.toggle('active');
}
async function setProvider(p){await api('/api/provider',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({provider:p})});refreshAll()}
async function setTask(t){await api('/api/task',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({task:t})});refreshAll()}
async function newThread(){S.messages=[];await api('/api/threads/new',{method:'POST'});refreshAll()}
async function loadThread(id){
  const d = await api('/api/threads/load',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({thread_id:id})});
  S.messages = d.messages||[];
  refreshAll();
}
async function deleteThread(id){await api('/api/threads/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({thread_id:id})});refreshAll()}

async function runSkill(skill, args){
  const d = await api('/api/skill',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({skill,args})});
  const el = document.getElementById('skillOut');
  el.style.display='block';
  el.style.borderColor = d.success ? 'rgba(0,255,136,.45)' : 'var(--danger)';
  el.textContent = `[${skill} · ${Math.round(d.latency_ms||0)}ms]\n${d.output}`;
}
async function runBench(sim){
  const d = await api('/api/bench',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({sim})});
  document.getElementById('inspBench').innerHTML = (d.rows||[]).map(r=>`
    <div style="display:flex;justify-content:space-between;background:var(--bg);padding:6px 8px;border-radius:6px;font-size:11.5px" class="mono">
      <span style="color:var(--neon)">${esc(r.provider)}</span><span>${Math.round(r.latency_ms)}ms · ${esc(r.status)}</span>
    </div>`).join('');
  return d.rows||[];
}
async function installSkill(){
  const src = v('skillSrc').trim(); if(!src) return;
  const d = await api('/api/install_skill',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({source:src})});
  alert(d.message||'Installed'); document.getElementById('skillSrc').value='';
}
async function exportTrace(){
  const d = await api('/api/export_trace',{method:'POST'});
  alert('Exported trace: ' + d.path);
}

function closeModals(){document.querySelectorAll('.modal-bg').forEach(x=>x.classList.remove('open'))}
function openSetup(){
  const sel = document.getElementById('setupProv');
  sel.innerHTML = (S.status?.provider_specs||[]).map(p=>`<option value="${esc(p.id)}">${esc(p.label)}</option>`).join('');
  updateSetupHint();
  document.getElementById('setupBg').classList.add('open');
}
function updateSetupHint(){
  const id = v('setupProv');
  const spec = (S.status?.provider_specs||[]).find(p=>p.id===id);
  document.getElementById('setupHint').textContent = spec?.hint || '';
}
async function saveSetup(){
  const id = v('setupProv'), key = v('setupKey').trim();
  const spec = (S.status?.provider_specs||[]).find(p=>p.id===id);
  const keys = {}; if(spec?.env_var && key) keys[spec.env_var] = key;
  await api('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({default_provider:id,keys,stream:S.status?.stream??true})});
  closeModals(); refreshAll();
}

function openPalette(){document.getElementById('paletteBg').classList.add('open');document.getElementById('palInput').value='';document.getElementById('palInput').focus();renderPalette()}
function paletteActions(){
  const list = [
    {t:'New Chat',s:'Clear current session and start fresh',b:'Ctrl+N',fn:newThread},
    {t:'Toggle Harness Inspector',s:'Show/hide telemetry & skill sandbox',b:'Ctrl+I',fn:toggleInspector},
    {t:'Setup Provider & API Key',s:'Configure .env credentials',b:'SETUP',fn:openSetup},
    {t:'Open Settings',s:'Providers, memory, Telegram, Mail & WhatsApp',b:'Ctrl+,',fn:openSettings},
    {t:'Run Provider Benchmark (Sim)',s:'Measure simulated latency',b:'BENCH',fn:()=>{if(!document.getElementById('inspector').classList.contains('open'))toggleInspector();runBench(true);}},
    {t:'Run Python Sandbox Self-Test',s:'Verify isolated run_python skill',b:'SKILL',fn:()=>{if(!document.getElementById('inspector').classList.contains('open'))toggleInspector();runSkill('run_python',{code:"import sys; print('NIC 2.0 Sandbox OK · Python', sys.version.split()[0])"});}},
  ];
  for(const p of S.status?.providers_loaded||[]) list.push({t:`Switch Provider: ${p}`,s:`Activate ${p}`,b:'LLM',fn:()=>setProvider(p)});
  return list;
}
function renderPalette(){
  const q = v('palInput').toLowerCase();
  const items = paletteActions().filter(x=>!q||x.t.toLowerCase().includes(q)||x.s.toLowerCase().includes(q)).slice(0,12);
  window._palItems = items;
  document.getElementById('palList').innerHTML = items.map((x,i)=>`
    <div class="sb-row" onclick="closeModals();window._palItems[${i}].fn()">
      <div><div class="mono" style="font-size:12.5px;font-weight:700">${esc(x.t)}</div><div style="font-size:11px;color:var(--muted)">${esc(x.s)}</div></div>
      <span class="mono" style="font-size:10.5px;color:var(--neon);background:rgba(0,255,136,.12);padding:2px 6px;border-radius:4px">${esc(x.b)}</span>
    </div>`).join('');
}
function runFirstPalette(){if(window._palItems?.[0]){closeModals();window._palItems[0].fn()}}

function openSettings(){document.getElementById('settingsBg').classList.add('open');renderSettingsTab()}
function showSettingsTab(tab, btn){
  S.settingsTab=tab;
  document.querySelectorAll('.tab-btn').forEach(b=>b.classList.remove('active'));
  if(btn) btn.classList.add('active');
  renderSettingsTab();
}
async function renderSettingsTab(){
  const st = S.status || await api('/api/status');
  const body = document.getElementById('tabBody');
  const t = S.settingsTab;
  if(t==='providers'){
    body.innerHTML = `
      <div class="sec-lbl">Default Provider</div>
      <select id="setDefProv">${(st.provider_specs||[]).map(p=>`<option value="${esc(p.id)}" ${p.id===st.provider?'selected':''}>${esc(p.label)}</option>`).join('')}</select>
      <div class="sec-lbl">API Keys (stored locally in .env)</div>
      ${(st.provider_specs||[]).filter(p=>p.env_var).map(p=>`
        <div style="display:flex;gap:10px;align-items:center">
          <div style="width:170px" class="mono"><div style="font-size:12px;font-weight:700">${esc(p.id.toUpperCase())} ${p.configured?'<span style="color:var(--neon)">ACTIVE</span>':''}</div><div style="font-size:10px;color:var(--muted)">${esc(p.env_var)}</div></div>
          <input data-env="${esc(p.env_var)}" type="password" style="flex:1" placeholder="${p.configured?'•••••••• (saved)':'Paste API key'}"/>
        </div>`).join('')}
      <div><button class="btn-neon" onclick="saveProvidersTab()">Save &amp; Apply</button></div>`;
  }else if(t==='memory'){
    body.innerHTML = `
      <div class="mono" style="font-size:12px">Turns: ${st.session_turns} · Vector Chunks: ${st.vector_chunks}</div>
      <div class="sec-lbl">User Profile Memory (data/MEMORY.md)</div>
      <textarea id="memEdit" rows="8" class="mono">${esc(st.user_memory||'')}</textarea>
      <div style="display:flex;gap:8px">
        <button class="btn-neon" onclick="api('/api/memory/save',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({content:v('memEdit')})}).then(refreshAll)">Save Profile</button>
        <button class="btn-ghost" onclick="api('/api/memory/consolidate',{method:'POST'}).then(refreshAll)">Distill Session</button>
        <button class="btn-ghost" onclick="api('/api/memory/clear',{method:'POST'}).then(()=>{S.messages=[];refreshAll()})">Clear Session</button>
      </div>`;
  }else if(t==='telegram'){
    body.innerHTML = `
      <div class="mono" style="font-size:12px">Status: <b style="color:var(--neon)">${st.telegram_running?'RUNNING':(st.telegram_configured?'READY':'NOT CONFIGURED')}</b></div>
      <input id="tgTok" type="password" placeholder="${st.telegram_configured?'•••••••• (saved)':'Bot token from @BotFather'}"/>
      <input id="tgIds" value="${esc(st.telegram_allowed_ids||'')}" placeholder="Allowed User IDs (comma-separated)"/>
      <div style="display:flex;gap:8px">
        <button class="btn-ghost" onclick="api('/api/telegram/save',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token:v('tgTok'),allowed_ids:v('tgIds')})}).then(refreshAll)">Save Config</button>
        <button class="btn-neon" onclick="api('/api/telegram/control',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:st.telegram_running?'stop':'start'})}).then(refreshAll)">${st.telegram_running?'Stop Bot':'Start Bot'}</button>
      </div>`;
  }else if(t==='mailwa'){
    body.innerHTML = `
      <div class="sec-lbl">Gmail IMAP / SMTP</div>
      <input id="mailAddr" value="${esc(st.gmail_email||'')}" placeholder="Email address"/>
      <input id="mailPass" type="password" placeholder="${st.gmail_configured?'•••••••• (saved)':'16-char Google App Password'}"/>
      <div class="sec-lbl">WhatsApp Bridge (${esc((st.wa_state||'stopped').toUpperCase())})</div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <button class="btn-neon" onclick="api('/api/wa/control',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:st.wa_running?'stop':'start'})}).then(()=>setTimeout(refreshAll,1200))">${st.wa_running?'Stop Bridge':'Start Bridge'}</button>
        <button class="btn-ghost" onclick="refreshAll().then(renderSettingsTab)">Refresh</button>
        <button class="btn-ghost" onclick="api('/api/wa/control',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'relink'})}).then(()=>setTimeout(()=>{refreshAll().then(renderSettingsTab)},1200))">Re-Link QR</button>
      </div>
      ${st.wa_qr_data_url?`<div class="qr-box"><img src="${st.wa_qr_data_url}"/></div>`:''}
      <input id="waCC" value="${esc(st.default_country_code||'91')}" placeholder="Default Country Code (91)"/>
      <input id="waAllowed" value="${esc(st.wa_allowed_jids||'')}" placeholder="Allowed Outbound Numbers/JIDs (optional)"/>
      <button class="btn-neon" onclick="api('/api/mail_config',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({email:v('mailAddr'),app_password:v('mailPass'),country_code:v('waCC'),wa_allowed_jids:v('waAllowed')})}).then(refreshAll)">Save Mail &amp; WhatsApp</button>`;
  }else if(t==='routines'){
    const rs = st.routines||[];
    body.innerHTML = rs.length ? rs.map(r=>`
      <div style="display:flex;justify-content:space-between;align-items:center;padding:8px;background:var(--bg);border:1px solid var(--border);border-radius:8px">
        <div><b class="mono">${esc(r.name)}</b> <span class="mono" style="font-size:11px;color:var(--neon-dim)">${esc(r.schedule||r.watch||'')}</span><div style="font-size:11.5px;color:var(--muted)">${esc(r.description||'')}</div></div>
        <button class="btn-ghost" onclick="api('/api/routines/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:'${esc(r.name)}'})}).then(()=>alert('Executed ${esc(r.name)}'))">Run Now</button>
      </div>`).join('') : '<div style="color:var(--muted)">No routines found under ./routines/</div>';
  }else if(t==='workspace'){
    const ws = st.workspace||{};
    body.innerHTML = `
      <select id="wsFile" onchange="document.getElementById('wsEdit').value=(S.status.workspace||{})[this.value.replace('.md','').toLowerCase()]||''"><option>SOUL.md</option><option>USER.md</option><option>HEARTBEAT.md</option></select>
      <textarea id="wsEdit" rows="12" class="mono">${esc(ws.soul||'')}</textarea>
      <div style="display:flex;gap:8px">
        <button class="btn-neon" onclick="api('/api/workspace/save',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({file:v('wsFile'),content:v('wsEdit')})}).then(refreshAll)">Save</button>
        <button class="btn-ghost" onclick="api('/api/workspace/heartbeat',{method:'POST'}).then(d=>alert(d.result||'OK'))">Run Heartbeat Now</button>
      </div>`;
  }else if(t==='bench'){
    body.innerHTML = `
      <div style="display:flex;gap:8px"><button class="btn-ghost" onclick="runBench(true).then(r=>renderBenchTable(r))">Run Sim</button><button class="btn-neon" onclick="runBench(false).then(r=>renderBenchTable(r))">Run Live</button></div>
      <div id="benchTbl"></div>`;
  }
}
function renderBenchTable(rows){
  document.getElementById('benchTbl').innerHTML = `<table><tr><th>Provider</th><th>Model</th><th>Latency</th><th>Tokens</th><th>Status</th></tr>${rows.map(r=>`<tr><td>${esc(r.provider)}</td><td>${esc(r.model)}</td><td>${Math.round(r.latency_ms)}ms</td><td>${esc(r.tokens||'')}</td><td>${esc(r.status)}</td></tr>`).join('')}</table>`;
}
async function saveProvidersTab(){
  const keys={};
  document.querySelectorAll('#tabBody input[data-env]').forEach(el=>{if(el.value.trim())keys[el.dataset.env]=el.value.trim()});
  await api('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({default_provider:v('setDefProv'),keys,stream:S.status?.stream??true})});
  closeModals(); refreshAll();
}

document.addEventListener('keydown', e=>{
  if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'){e.preventDefault();openPalette()}
  if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='i'){e.preventDefault();toggleInspector()}
  if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='n'){e.preventDefault();newThread()}
  if((e.ctrlKey||e.metaKey)&&e.key===','){e.preventDefault();openSettings()}
  if(e.key==='Escape') closeModals();
});

refreshAll();
</script>
</body>
</html>
"""


class WebAppContext:
    def __init__(self, config_path: str = "config.yaml", env_path: str = ".env") -> None:
        self.env_path = env_path
        self.config_path = config_path
        self.agent = Agent(config_path=config_path)
        self.state = BridgeState(thread_store=ThreadStore())
        try:
            self.state.scheduler = RoutineScheduler(agent=self.agent)
        except Exception:
            self.state.scheduler = None
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

        if (Path.home() / ".parmana" / "wa_auth" / "creds.json").exists():
            try:
                self.state.start_wa_bridge(env_path=self.env_path)
            except Exception:
                pass

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def run_coro(self, coro: Any, timeout: float = 120.0) -> Any:
        fut = asyncio.run_coroutine_threadsafe(coro, self.loop)
        return fut.result(timeout=timeout)

    def shutdown(self) -> None:
        self.state.stop_wa_bridge()
        self.state.stop_telegram()
        if self.loop.is_running():
            self.loop.call_soon_threadsafe(self.loop.stop)


def build_status_json(ctx: WebAppContext) -> dict[str, Any]:
    payload = build_status_payload(ctx.agent, env_path=ctx.env_path, state=ctx.state)
    payload["ok"] = True
    payload["threads"] = ctx.state.thread_store.list_threads() if ctx.state.thread_store else []
    qr_data_url = None
    if payload.get("wa_has_qr") and payload.get("wa_state") != "connected":
        wa_url = os.getenv("WA_BRIDGE_URL", "http://127.0.0.1:8765").rstrip("/")
        try:
            r_qr = httpx.get(f"{wa_url}/qr", timeout=1.0)
            if r_qr.status_code == 200:
                qr_data_url = r_qr.json().get("qrDataUrl")
        except Exception:
            pass
    payload["wa_qr_data_url"] = qr_data_url
    return payload


def make_handler(ctx: WebAppContext):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or 0)
            body = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(body.decode("utf-8") or "{}")

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/":
                raw = _HTML_PAGE.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            if parsed.path == "/api/status":
                return self._send_json(200, build_status_json(ctx))

            self._send_json(404, {"ok": False, "error": "Not found"})

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            try:
                body = self._read_json()

                if parsed.path == "/api/chat":
                    msg = str(body.get("message") or "").strip()
                    if not msg:
                        return self._send_json(400, {"ok": False, "error": "Empty message"})
                    verify = bool(body.get("verify", False))
                    res = ctx.run_coro(ctx.agent.run(user_input=msg, stream=False, verify=verify))
                    if ctx.state.thread_store:
                        if not ctx.state.active_thread_id:
                            ctx.state.active_thread_id = ctx.state.thread_store.create_thread(provider=res.provider)["id"]
                        ctx.state.thread_store.append_turn(
                            thread_id=ctx.state.active_thread_id,
                            user_text=msg,
                            assistant_reply=res.reply,
                            provider=res.provider,
                            model=res.model,
                            tool_calls=[tc.get("tool", "") for tc in res.tool_calls],
                            latency_ms=res.latency_ms,
                            input_tokens=res.input_tokens,
                            output_tokens=res.output_tokens,
                        )
                    return self._send_json(200, {
                        "ok": True,
                        "reply": res.reply,
                        "provider": res.provider,
                        "model": res.model,
                        "tool_calls": [tc.get("tool", "") for tc in res.tool_calls],
                        "proofs": [p.model_dump() if hasattr(p, "model_dump") else p for p in getattr(res, "proofs", [])],
                        "verified": bool(getattr(res, "verified", False)),
                        "latency_ms": round(res.latency_ms, 1),
                        "input_tokens": res.input_tokens,
                        "output_tokens": res.output_tokens,
                    })

                if parsed.path == "/api/provider":
                    prov = str(body.get("provider") or "").strip()
                    ctx.agent.set_provider(prov)
                    return self._send_json(200, {"ok": True})

                if parsed.path == "/api/task":
                    task = str(body.get("task") or "")
                    routing = ctx.agent._cfg.get("routing", {})
                    if task not in routing:
                        return self._send_json(400, {"ok": False, "error": f"Unknown task '{task}'"})
                    ctx.agent.set_provider(routing[task])
                    return self._send_json(200, {"ok": True})

                if parsed.path == "/api/threads/new":
                    ctx.agent.clear_session()
                    if ctx.state.thread_store:
                        ctx.state.active_thread_id = ctx.state.thread_store.create_thread(provider=ctx.agent._provider)["id"]
                    return self._send_json(200, {"ok": True})

                if parsed.path == "/api/threads/load":
                    tid = str(body.get("thread_id") or "")
                    msgs: list[dict[str, Any]] = []
                    if ctx.state.thread_store:
                        ctx.state.active_thread_id = tid
                        data = ctx.state.thread_store.get_thread(tid) or {}
                        msgs = data.get("messages") or []
                        ctx.state.thread_store.restore_session(tid, ctx.agent._session)
                    return self._send_json(200, {"ok": True, "messages": msgs})

                if parsed.path == "/api/threads/delete":
                    tid = str(body.get("thread_id") or "")
                    if ctx.state.thread_store:
                        ctx.state.thread_store.delete_thread(tid)
                        if ctx.state.active_thread_id == tid:
                            ctx.state.active_thread_id = None
                    return self._send_json(200, {"ok": True})

                if parsed.path == "/api/skill":
                    skill = str(body.get("skill") or "")
                    args = dict(body.get("args") or {})
                    t0 = time.monotonic()
                    res = ctx.run_coro(ctx.agent._registry.call(skill, args))
                    return self._send_json(200, {
                        "ok": True,
                        "success": bool(res.success),
                        "output": str(res.output if res.success else (res.error or res.output)),
                        "latency_ms": round((time.monotonic() - t0) * 1000, 1),
                    })

                if parsed.path == "/api/bench":
                    from LLM_Gateway.provider_router import Message
                    sim = bool(body.get("sim", True))
                    providers = ctx.agent._router.list_providers()
                    rows = []
                    for p in providers[:5]:
                        if sim:
                            rows.append({"provider": p, "model": f"{p}-sim", "latency_ms": 25.0, "tokens": "16/22", "status": "OK"})
                        else:
                            t0 = time.monotonic()
                            try:
                                r = ctx.run_coro(ctx.agent._router.chat([Message(role="user", content="Say ok")], provider=p, stream=False), timeout=20.0)
                                rows.append({"provider": p, "model": r.model, "latency_ms": round((time.monotonic() - t0) * 1000, 1), "tokens": f"{r.input_tokens}/{r.output_tokens}", "status": "OK"})
                            except Exception as exc:
                                rows.append({"provider": p, "model": "-", "latency_ms": round((time.monotonic() - t0) * 1000, 1), "tokens": "0/0", "status": str(exc)[:30]})
                    return self._send_json(200, {"ok": True, "rows": rows})

                if parsed.path == "/api/install_skill":
                    src = str(body.get("source") or "").strip()
                    dest = install_md_skill(src)
                    discover_md_skills(registry)
                    return self._send_json(200, {"ok": True, "message": f"Installed into {dest}"})

                if parsed.path == "/api/export_trace":
                    out_dir = Path.cwd() / "data" / "traces"
                    out_dir.mkdir(parents=True, exist_ok=True)
                    tid = ctx.state.active_thread_id or "session"
                    path = out_dir / f"trace_{tid}_{int(time.time())}.md"
                    lines = [f"# NIC 2.0 Proof Trace ({tid})\n"]
                    for m in ctx.agent._session.get_history():
                        lines.append(f"## {m.role.upper()}\n{m.content}\n")
                    path.write_text("\n".join(lines), encoding="utf-8")
                    return self._send_json(200, {"ok": True, "path": str(path)})

                if parsed.path == "/api/settings":
                    def_prov = str(body.get("default_provider") or "").strip()
                    keys = body.get("keys") or {}
                    stream = bool(body.get("stream", True))
                    updates = {k: str(v).strip() for k, v in keys.items() if str(v).strip()}
                    if def_prov:
                        updates["DEFAULT_PROVIDER"] = def_prov
                    for k, v in updates.items():
                        os.environ[k] = v
                    if updates:
                        upsert_env_vars(updates, env_path=ctx.env_path)
                    ctx.agent._stream = stream
                    if def_prov:
                        try:
                            ctx.agent.reload_router(provider=def_prov)
                        except Exception:
                            pass
                    return self._send_json(200, {"ok": True})

                if parsed.path == "/api/memory/save":
                    ctx.agent._user_memory.write_memory(str(body.get("content") or ""))
                    return self._send_json(200, {"ok": True})

                if parsed.path == "/api/memory/consolidate":
                    ctx.run_coro(ctx.agent.consolidate_memory())
                    return self._send_json(200, {"ok": True})

                if parsed.path == "/api/memory/clear":
                    ctx.agent.clear_session()
                    if ctx.state:
                        ctx.state.active_thread_id = None
                    return self._send_json(200, {"ok": True})

                if parsed.path == "/api/telegram/save":
                    updates = {}
                    tok = str(body.get("token") or "").strip()
                    ids = str(body.get("allowed_ids") or "").strip()
                    if tok:
                        updates["TELEGRAM_BOT_TOKEN"] = tok
                        os.environ["TELEGRAM_BOT_TOKEN"] = tok
                    updates["TELEGRAM_ALLOWED_USER_IDS"] = ids
                    os.environ["TELEGRAM_ALLOWED_USER_IDS"] = ids
                    upsert_env_vars(updates, env_path=ctx.env_path)
                    return self._send_json(200, {"ok": True})

                if parsed.path == "/api/telegram/control":
                    act = str(body.get("action") or "")
                    if act == "start":
                        ctx.state.start_telegram(env_path=ctx.env_path)
                    else:
                        ctx.state.stop_telegram()
                    return self._send_json(200, {"ok": True})

                if parsed.path == "/api/mail_config":
                    updates = {}
                    for k, env_k in (("email", "GMAIL_EMAIL"), ("app_password", "GMAIL_APP_PASSWORD"), ("country_code", "DEFAULT_COUNTRY_CODE"), ("wa_allowed_jids", "WA_ALLOWED_SEND_JIDS")):
                        val = str(body.get(k) or "").strip()
                        if val or k in ("wa_allowed_jids",):
                            updates[env_k] = val
                            os.environ[env_k] = val
                    if updates:
                        upsert_env_vars(updates, env_path=ctx.env_path)
                    return self._send_json(200, {"ok": True})

                if parsed.path == "/api/wa/control":
                    act = str(body.get("action") or "")
                    if act == "start":
                        ctx.state.start_wa_bridge(env_path=ctx.env_path)
                    elif act == "stop":
                        ctx.state.stop_wa_bridge()
                    elif act == "relink":
                        if not ctx.state.wa_running():
                            ctx.state.start_wa_bridge(env_path=ctx.env_path)
                        httpx.post(f"{os.getenv('WA_BRIDGE_URL', 'http://127.0.0.1:8765').rstrip('/')}/relink", json={}, timeout=4.0)
                    return self._send_json(200, {"ok": True})

                if parsed.path == "/api/routines/run":
                    if not ctx.state.scheduler:
                        return self._send_json(400, {"ok": False, "error": "Scheduler unavailable"})
                    res = ctx.run_coro(ctx.state.scheduler.run_routine(str(body.get("name") or "")))
                    return self._send_json(200, {"ok": True, "result": str(res)})

                if parsed.path == "/api/workspace/save":
                    ctx.agent._workspace.write_file(str(body.get("file") or "SOUL.md"), str(body.get("content") or ""))
                    return self._send_json(200, {"ok": True})

                if parsed.path == "/api/workspace/heartbeat":
                    if not ctx.state.scheduler:
                        return self._send_json(400, {"ok": False, "error": "Scheduler unavailable"})
                    res = ctx.run_coro(ctx.state.scheduler.run_heartbeat())
                    return self._send_json(200, {"ok": True, "result": str(res)})

                return self._send_json(404, {"ok": False, "error": "Not found"})
            except Exception as exc:
                return self._send_json(500, {"ok": False, "error": str(exc)})

    return Handler


def _open_app_window(url: str) -> None:
    if sys.platform == "win32":
        for exe in (
            shutil.which("msedge"),
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            shutil.which("chrome"),
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        ):
            if exe and Path(exe).exists():
                try:
                    subprocess.Popen([exe, f"--app={url}"])
                    return
                except Exception:
                    pass
    webbrowser.open(url)


def run_web_server(
    host: str = "127.0.0.1",
    port: int = 8787,
    open_browser: bool = True,
    config_path: str = "config.yaml",
    env_path: str = ".env",
) -> None:
    ctx = WebAppContext(config_path=config_path, env_path=env_path)
    server = ThreadingHTTPServer((host, port), make_handler(ctx))
    url = f"http://{host}:{port}"
    print(f"NIC 2.0 Web Console running at {url}")
    if open_browser:
        threading.Timer(0.8, lambda: _open_app_window(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        ctx.shutdown()
