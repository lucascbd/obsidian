"""
app.py — Interface web do agente. Acessível via browser na rede local.
"""

import os
import queue
import json
import logging
import threading

# O agent é o ÚNICO dono do modelo de embeddings (modo local). EMBED_REMOTE_URL é
# só para o watcher; se vier no arquivo de env compartilhado, ignora aqui.
os.environ.pop("EMBED_REMOTE_URL", None)
from flask import Flask, request, jsonify, render_template_string, Response, stream_with_context
from flask_cors import CORS
from agent import ask, weekly_summary, summarize_meeting, vault_review, normalize_tags, purge_vault, ingest_file, ingest_url, ingest_zip, get_vaults, stop_agent, reset_stop, tool_read_note, reindex_vault, rebuild_indices, obsidian_maintenance, generate_output, ingest_email, process_email_payload, enqueue_event, process_event_payload
from core import vault_fs
from core import settings as app_settings

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [agent] %(levelname)s — %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger(__name__)

app = Flask(__name__)
CORS(app)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "dev-key")

# ── HTML da interface ────────────────────────────────────────────────────────
HTML = """<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Mordomo do Conhecimento</title>
<style>
  @import url('https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap');
  :root{
    --bg:#0f1117; --surface:#181c27; --surface2:#1e2335; --border:#272d42;
    --accent:#4f7fff; --accent2:#7c5cff; --text:#e2e8f0; --muted:#64748b; --label:#94a3b8;
    --green:#3ecf8e; --amber:#f5a623; --red:#ef4e6b;
  }
  *{box-sizing:border-box;margin:0;padding:0}
  /* Scrollbar no tema dark — fina, arredondada, discreta */
  /* scrollbar-width/color só no Firefox: no Chrome/Edge recentes elas desativam o
     ::-webkit-scrollbar e a barra fina nativa do Windows mostra as setinhas. */
  @supports (-moz-appearance:none){*{scrollbar-width:thin;scrollbar-color:var(--border) transparent}}
  ::-webkit-scrollbar{width:10px;height:10px}
  ::-webkit-scrollbar-button{display:none;width:0;height:0}
  ::-webkit-scrollbar-track{background:transparent}
  ::-webkit-scrollbar-thumb{background:var(--border);border:2px solid transparent;background-clip:padding-box;border-radius:8px}
  ::-webkit-scrollbar-thumb:hover{background:var(--muted);border:2px solid transparent;background-clip:padding-box}
  ::-webkit-scrollbar-corner{background:transparent}
  body{font-family:'Inter',sans-serif;background:var(--bg);color:var(--text);height:100vh;display:flex;flex-direction:column;overflow:hidden}
  header{border-bottom:1px solid var(--border);padding:12px 20px;display:flex;align-items:center;justify-content:space-between;flex-shrink:0}
  header .brand{display:flex;align-items:center;gap:10px}
  header h1{font-size:15px;font-weight:600}
  .vault-badge{font-size:11px;color:var(--label);background:var(--surface2);border:1px solid var(--border);padding:3px 9px;border-radius:20px;font-family:'JetBrains Mono',monospace}
  .gear{background:var(--surface);border:1px solid var(--border);color:var(--label);width:36px;height:36px;border-radius:9px;cursor:pointer;font-size:16px;display:flex;align-items:center;justify-content:center}
  .gear:hover{background:var(--surface2);color:var(--text)}
  .layout{display:flex;flex:1;overflow:hidden}

  /* ── Sidebar (Assistente) ── */
  .sidebar{width:340px;flex-shrink:0;border-right:1px solid var(--border);display:flex;flex-direction:column;overflow:hidden}
  .side-head{padding:12px 14px 8px;font-size:11px;letter-spacing:.8px;text-transform:uppercase;color:var(--muted)}
  .chat{flex:1;overflow-y:auto;padding:10px 14px;display:flex;flex-direction:column;gap:10px}
  .chat::-webkit-scrollbar{width:4px}.chat::-webkit-scrollbar-thumb{background:var(--border);border-radius:2px}
  .chat-empty{color:var(--muted);font-size:12px;text-align:center;margin:auto;padding:20px;line-height:1.6}
  .msg{display:flex;flex-direction:column;gap:4px;max-width:100%}
  .msg.user{align-items:flex-end}
  .bubble{padding:9px 12px;border-radius:11px;font-size:13px;line-height:1.55;white-space:pre-wrap;word-break:break-word}
  .msg.user .bubble{background:var(--accent);color:#fff;border-bottom-right-radius:3px}
  .msg.agent .bubble{background:var(--surface);border:1px solid var(--border);border-bottom-left-radius:3px}
  .bubble.md{white-space:normal}
  .bubble.md h3,.bubble.md h4,.bubble.md h5,.bubble.md h6{font-size:14px;font-weight:600;margin:10px 0 4px;color:var(--text)}
  .bubble.md p{margin:6px 0}
  .bubble.md ul,.bubble.md ol{margin:6px 0;padding-left:20px}
  .bubble.md li{margin:3px 0}
  .bubble.md strong{font-weight:600;color:var(--text)}
  .bubble.md code{background:var(--surface2);padding:1px 5px;border-radius:4px;font-family:'JetBrains Mono',monospace;font-size:12px}
  .bubble.md a{color:var(--accent)}
  .bubble.md pre.md-code{background:var(--bg);border:1px solid var(--border);border-radius:8px;padding:10px 12px;margin:8px 0;overflow-x:auto;white-space:pre;font-family:'JetBrains Mono',monospace;font-size:11.5px;line-height:1.35}
  .bubble.md pre.md-code code{background:none;padding:0;font-size:inherit;border-radius:0}
  .bubble.md .md-diagram{border:1px solid var(--border);border-radius:8px;padding:10px;margin:8px 0;overflow-x:auto;text-align:center;cursor:zoom-in;background:var(--bg)}
  .bubble.md .md-diagram svg{max-width:100%;height:auto}
  .bubble.md pre.mermaid{margin:0;white-space:pre;text-align:left;font-family:'JetBrains Mono',monospace;font-size:11px;color:var(--muted)}
  .diagram-overlay{position:fixed;inset:0;background:rgba(0,0,0,.78);z-index:1000;display:flex;align-items:center;justify-content:center;padding:24px;cursor:zoom-out}
  .diagram-box{background:var(--bg);border:1px solid var(--border);border-radius:12px;padding:24px;max-width:95vw;max-height:92vh;overflow:auto}
  .diagram-box svg{max-width:none!important;min-width:min(900px,85vw);height:auto}
  .bubble.md .md-table{overflow-x:auto;margin:8px 0;border:1px solid var(--border);border-radius:8px}
  .bubble.md table{border-collapse:collapse;font-size:12px;width:100%}
  .bubble.md th,.bubble.md td{border-bottom:1px solid var(--border);padding:6px 9px;vertical-align:top}
  .bubble.md th{background:var(--surface2);font-weight:600;color:var(--text);white-space:nowrap}
  .bubble.md tr:last-child td{border-bottom:none}
  .bubble.md tbody tr:nth-child(even) td{background:rgba(255,255,255,.025)}
  .bubble.md hr{border:none;border-top:1px solid var(--border);margin:12px 0}
  .bubble.md blockquote{border-left:3px solid var(--border);padding:2px 0 2px 10px;margin:6px 0;color:var(--label)}
  .bubble.md>*:first-child{margin-top:0}
  .bubble.md>*:last-child{margin-bottom:0}
  .sources{display:flex;gap:4px;flex-wrap:wrap}
  .src-tag{font-size:9px;padding:1px 6px;border-radius:4px;background:var(--surface2);border:1px solid var(--border);color:var(--muted);font-family:'JetBrains Mono',monospace}
  .prog-list{padding:7px 11px;background:var(--surface);border:1px solid var(--border);border-radius:11px;display:flex;flex-direction:column;gap:3px}
  .prog-item{font-size:11px;color:var(--muted);font-family:'JetBrains Mono',monospace;display:flex;gap:6px}
  .prog-item .t-name{color:var(--accent);min-width:84px;flex-shrink:0}
  .typing-wrap{display:flex;gap:5px;padding:9px 12px;background:var(--surface);border:1px solid var(--border);border-radius:11px;width:fit-content}
  .typing-wrap span{width:6px;height:6px;border-radius:50%;background:var(--muted);animation:b 1.2s infinite}
  .typing-wrap span:nth-child(2){animation-delay:.2s}.typing-wrap span:nth-child(3){animation-delay:.4s}
  @keyframes b{0%,60%,100%{transform:translateY(0)}30%{transform:translateY(-5px)}}
  .side-actions{display:flex;flex-wrap:wrap;gap:5px;padding:8px 14px;border-top:1px solid var(--border)}
  .chip{background:var(--surface);border:1px solid var(--border);color:var(--label);font-size:11px;padding:5px 9px;border-radius:7px;cursor:pointer;font-family:'Inter',sans-serif}
  .chip:hover{background:var(--surface2);color:var(--text)}
  .input-wrap{border-top:1px solid var(--border);padding:10px 14px;display:flex;gap:7px;align-items:flex-end}
  textarea#input{flex:1;background:var(--surface);border:1px solid var(--border);border-radius:9px;padding:9px 11px;color:var(--text);font-family:'Inter',sans-serif;font-size:13px;resize:none;outline:none;max-height:120px;line-height:1.4}
  textarea#input:focus{border-color:var(--accent)}
  .send-btn{background:var(--accent);border:none;color:#fff;width:38px;height:38px;border-radius:9px;cursor:pointer;font-size:15px;flex-shrink:0}
  .send-btn:disabled{opacity:.5;cursor:not-allowed}
  #stop-btn{display:none;background:var(--red)}

  /* ── Dashboard (3 tiles) ── */
  .main{flex:1;overflow-y:auto;padding:20px;display:grid;grid-template-columns:repeat(3,1fr);gap:16px;align-content:start}
  @media(max-width:1100px){.main{grid-template-columns:1fr}}
  .tile{background:var(--surface);border:1px solid var(--border);border-radius:14px;display:flex;flex-direction:column;min-height:340px;overflow:hidden}
  .tile-head{padding:14px 16px;border-bottom:1px solid var(--border);display:flex;align-items:center;gap:10px}
  .tile-ico{width:34px;height:34px;border-radius:9px;display:flex;align-items:center;justify-content:center;font-size:17px;flex-shrink:0}
  .tile-ico.email{background:rgba(79,127,255,.15)}
  .tile-ico.teams{background:rgba(124,92,255,.15)}
  .tile-ico.todo{background:rgba(62,207,142,.15)}
  .tile-head h2{font-size:14px;font-weight:600;flex:1}
  .tile-count{font-size:11px;color:var(--muted);background:var(--surface2);border:1px solid var(--border);padding:2px 8px;border-radius:20px;font-family:'JetBrains Mono',monospace}
  .tile-body{flex:1;overflow-y:auto;padding:12px 14px;display:flex;flex-direction:column;gap:9px}
  .tile-empty{margin:auto;text-align:center;color:var(--muted);font-size:12px;line-height:1.6;padding:24px 12px}
  .tile-empty .big{font-size:30px;opacity:.5;margin-bottom:8px}
  .soon{display:inline-block;margin-top:10px;font-size:10px;color:var(--amber);border:1px solid rgba(245,166,35,.3);background:rgba(245,166,35,.08);padding:2px 8px;border-radius:20px}
  /* cards de exemplo (estrutura p/ dados futuros do Graph) */
  .card{background:var(--surface2);border:1px solid var(--border);border-radius:10px;padding:11px 12px;display:flex;flex-direction:column;gap:6px}
  .card .c-top{display:flex;justify-content:space-between;gap:8px;font-size:11px;color:var(--muted)}
  .card .c-title{font-size:13px;font-weight:600;color:var(--text)}
  .card .c-snippet{font-size:12px;color:var(--label);line-height:1.5}
  .card .c-actions{display:flex;gap:6px;margin-top:2px}
  .c-btn{font-size:11px;padding:4px 10px;border-radius:7px;border:1px solid var(--border);cursor:pointer;background:var(--surface);color:var(--label)}
  .c-btn.ok{background:var(--green);color:#06281c;border-color:transparent}
  .c-btn:hover{filter:brightness(1.1)}
  .todo-item{display:flex;align-items:flex-start;gap:8px;font-size:13px;color:var(--text)}
  .todo-item input{margin-top:3px}
  .todo-item.done .todo-title{text-decoration:line-through;color:var(--muted)}
  .todo-main{flex:1;min-width:0}
  .todo-title{line-height:1.35;word-break:break-word}
  .todo-meta{font-size:11px;color:var(--muted);margin-top:1px}
  .todo-link{color:var(--green);text-decoration:none;font-weight:600;margin-left:4px}
  .todo-link:hover{text-decoration:underline}
  .todo-check{flex-shrink:0;width:20px;height:20px;line-height:18px;text-align:center;border-radius:6px;border:1.5px solid var(--border);background:var(--surface);color:var(--muted);cursor:pointer;font-size:12px;padding:0;margin-top:1px}
  .todo-check:hover{border-color:var(--green);color:var(--green);background:rgba(16,185,129,.08)}
  .todo-restore{flex-shrink:0;border:1px solid var(--border);background:var(--surface);color:var(--label);border-radius:6px;cursor:pointer;font-size:13px;padding:2px 8px}
  .todo-restore:hover{filter:brightness(1.15)}
  .hist-btn{border:1px solid var(--border);background:var(--surface2);color:var(--muted);border-radius:8px;cursor:pointer;font-size:13px;padding:3px 8px;line-height:1}
  .hist-btn:hover,.hist-btn.on{border-color:var(--accent);color:var(--text)}
  .prio-chip{border:1px solid var(--border);background:transparent;color:var(--muted);border-radius:20px;font:inherit;font-size:10px;padding:1px 8px;cursor:pointer;margin-right:2px}
  .prio-chip:hover{border-color:var(--accent);color:var(--text)}
  .prio-chip.p-alta{background:rgba(239,68,68,.15);border-color:var(--red);color:var(--red)}
  .prio-chip.p-media{background:rgba(245,158,11,.15);border-color:var(--amber);color:var(--amber)}
  .prio-chip.p-baixa{background:var(--surface2);color:var(--label)}
  .due{color:var(--amber)} .due.late{color:var(--red);font-weight:600}
  .mini-select{background:var(--surface2);border:1px solid var(--border);color:var(--label);border-radius:8px;font:inherit;font-size:11px;padding:3px 6px;cursor:pointer}
  .mail .c-top{align-items:center}
  .mail-from{font-weight:600;color:var(--label);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .mail .c-actions{align-items:center;flex-wrap:wrap}
  .mail .sp{flex:1}
  .mail-st{font-size:12px;color:var(--label)} .mail-st.err{color:var(--amber)}
  .lnk{background:none;border:none;color:var(--accent);font:inherit;font-size:11px;cursor:pointer;text-decoration:underline;padding:0}
  .maint-info{font-size:11px;color:var(--label);line-height:1.6;background:var(--surface2);border:1px solid var(--border);border-radius:8px;padding:8px 10px;margin-top:4px}
  .hist-bar{font-size:11px;color:var(--muted);padding:2px 2px 8px;border-bottom:1px solid var(--border);margin-bottom:8px}
  .prio-dot{width:8px;height:8px;border-radius:50%;flex-shrink:0;margin-top:5px}
  .c-draft{width:100%;box-sizing:border-box;resize:vertical;font-family:inherit;font-size:12px;line-height:1.5;color:var(--text);background:var(--surface);border:1px solid var(--border);border-radius:7px;padding:7px 8px}

  /* ── Modais ── */
  .modal-overlay{position:fixed;inset:0;background:rgba(0,0,0,.6);display:none;align-items:center;justify-content:center;z-index:50}
  .modal-overlay.open{display:flex}
  .modal{background:var(--surface);border:1px solid var(--border);border-radius:14px;padding:20px;width:440px;max-width:92vw;max-height:88vh;overflow-y:auto;display:flex;flex-direction:column;gap:14px}
  .modal h3{font-size:15px;font-weight:600}
  .modal .field{display:flex;flex-direction:column;gap:6px}
  .modal label{font-size:12px;color:var(--label);font-weight:500}
  .modal .hint{font-size:11px;color:var(--muted);line-height:1.5}
  .modal select,.modal input[type=text],.modal input[type=time],.modal textarea{background:var(--surface2);border:1px solid var(--border);border-radius:8px;padding:9px 11px;color:var(--text);font-size:13px;font-family:'Inter',sans-serif;outline:none;resize:vertical}
  .modal select:focus,.modal input:focus,.modal textarea:focus{border-color:var(--accent)}
  .sec{border-top:1px solid var(--border);padding-top:12px;display:flex;flex-direction:column;gap:10px}
  .sec-title{font-size:11px;letter-spacing:.6px;text-transform:uppercase;color:var(--muted)}
  .times{display:flex;flex-wrap:wrap;gap:6px}
  .time-pill{display:flex;align-items:center;gap:6px;background:var(--surface2);border:1px solid var(--border);border-radius:20px;padding:3px 6px 3px 11px;font-size:12px;font-family:'JetBrains Mono',monospace}
  .time-pill button{background:none;border:none;color:var(--muted);cursor:pointer;font-size:14px}
  .time-pill button:hover{color:var(--red)}
  .add-time{display:flex;gap:6px}
  .modal-btns{display:flex;justify-content:flex-end;gap:8px;margin-top:4px}
  .modal.tabbed{width:540px;height:min(620px,88vh);overflow:hidden;gap:12px}
  .tabs{display:flex;gap:4px;border-bottom:1px solid var(--border);flex-shrink:0}
  .tab{background:none;border:none;border-bottom:2px solid transparent;color:var(--muted);font:inherit;font-size:13px;padding:8px 12px;cursor:pointer;margin-bottom:-1px}
  .tab:hover{color:var(--text)}
  .tab.on{color:var(--text);border-bottom-color:var(--accent)}
  .tab-panes{flex:1;min-height:0;overflow-y:auto;padding-right:4px}
  .tab-pane{display:none;flex-direction:column;gap:14px}
  .tab-pane.on{display:flex}
  .tab-pane > .sec:first-child{border-top:none;padding-top:0}
  .modal.tabbed .modal-btns{flex-shrink:0;border-top:1px solid var(--border);padding-top:12px;margin-top:0}
  .btn-cancel{background:var(--surface2);border:1px solid var(--border);color:var(--label);padding:8px 16px;border-radius:8px;cursor:pointer;font-size:13px}
  .btn-ok{background:var(--accent);border:none;color:#fff;padding:8px 16px;border-radius:8px;cursor:pointer;font-size:13px}
  .btn-sub{background:var(--surface2);border:1px solid var(--border);color:var(--text);padding:8px 12px;border-radius:8px;cursor:pointer;font-size:12px}
  .btn-sub:hover{background:var(--border)}
</style>
<script src="/static/vendor/mermaid-11.4.1.min.js" defer></script>
</head>
<body>
<header>
  <div class="brand">
    <h1>🤵 Mordomo do Conhecimento</h1>
    <span class="vault-badge" id="vault-badge">—</span>
  </div>
  <button class="gear" onclick="openSettings()" title="Configurações">⚙️</button>
</header>

<div class="layout">
  <!-- Assistente -->
  <aside class="sidebar">
    <div class="side-head">Assistente</div>
    <div class="chat" id="chat">
      <div class="chat-empty" id="chat-empty">Converse com o agente, importe arquivos/URLs ou gere conteúdo a partir do vault.</div>
    </div>
    <div class="side-actions">
      <button class="chip" onclick="document.getElementById('file-input').click()">📎 Arquivo</button>
      <button class="chip" onclick="promptURL()">🔗 URL</button>
      <input type="file" id="file-input" style="display:none" onchange="if(this.files[0]){uploadFile(this.files[0]);this.value=''}">
    </div>
    <div class="input-wrap">
      <textarea id="input" rows="1" placeholder="Pergunte ao agente…" oninput="autoGrow(this)" onkeydown="if(event.key==='Enter'&&!event.shiftKey){event.preventDefault();sendMessage()}"></textarea>
      <button class="send-btn" id="send-btn" onclick="sendMessage()">➤</button>
      <button class="send-btn" id="stop-btn" onclick="stopAgent()">■</button>
    </div>
  </aside>

  <!-- Dashboard -->
  <main class="main">
    <section class="tile">
      <div class="tile-head"><div class="tile-ico email">📧</div><h2>Email</h2><span class="tile-count" id="email-count">0</span></div>
      <div class="tile-body" id="email-body">
        <div class="tile-empty"><div class="big">📧</div>Os emails processados aparecem aqui. Em cada um você pode gerar um rascunho de resposta.</div>
      </div>
    </section>

    <section class="tile">
      <div class="tile-head"><div class="tile-ico teams">💬</div><h2>Chat (Teams)</h2><span class="tile-count" id="chat-count">0</span></div>
      <div class="tile-body" id="chat-body">
        <div class="tile-empty"><div class="big">💬</div>Respostas sugeridas para conversas do Microsoft Teams aparecem aqui como rascunhos, para você aprovar e enviar.<br><span class="soon">Microsoft Graph — em breve</span></div>
      </div>
    </section>

    <section class="tile">
      <div class="tile-head"><div class="tile-ico todo">✅</div><h2>To-dos</h2><span class="tile-count" id="todo-count">0</span><select class="mini-select" id="todo-sort" onchange="setTodoSort(this.value)" title="Ordenar"><option value="created">Inclusão</option><option value="due">Prazo</option><option value="priority">Prioridade</option></select><button class="hist-btn" id="todo-hist-btn" onclick="toggleTodoHistory()" title="Histórico de concluídas">🕑</button></div>
      <div class="tile-body" id="todo-body">
        <div class="tile-empty"><div class="big">✅</div>Tarefas extraídas dos seus emails aparecem aqui.</div>
      </div>
    </section>
  </main>
</div>


<!-- Modal: Configurações -->
<div class="modal-overlay" id="settings-modal">
  <div class="modal tabbed">
    <h3>⚙️ Configurações</h3>
    <div class="tabs">
      <button class="tab on" data-tab="geral" onclick="setTab('geral')">Geral</button>
      <button class="tab" data-tab="email" onclick="setTab('email')">Email</button>
      <button class="tab" data-tab="manutencao" onclick="setTab('manutencao')">Manutenção</button>
      <button class="tab" data-tab="avancado" onclick="setTab('avancado')">Avançado</button>
    </div>
    <div class="tab-panes">
      <div class="tab-pane on" data-pane="geral">
        <div class="field">
          <label>Modelo (LLM)</label>
          <select id="set-model">
            <option value="sonnet">Claude Sonnet — equilíbrio (padrão)</option>
            <option value="opus">Claude Opus — máxima capacidade</option>
            <option value="haiku">Claude Haiku — rápido e econômico</option>
          </select>
          <div class="hint">Usa sua assinatura Claude Pro. Modelos mais fortes consomem mais da sua cota.</div>
        </div>
      </div>
      <div class="tab-pane" data-pane="email">
        <div class="field">
          <label>Coletor — intervalo de verificação (segundos)</label>
          <input type="text" id="set-poll" placeholder="300">
          <div class="hint">De quanto em quanto tempo o coletor de email busca mensagens novas. Padrão 300 (5 min). Mínimo 30.</div>
        </div>

        <div class="field">
          <label>Filtro do coletor — ignorar (um por linha)</label>
          <textarea id="set-skip" rows="4" placeholder="trecho de remetente ou assunto, ex:&#10;newsletter&#10;iqviafan@iqvia.com&#10;promo"></textarea>
          <div class="hint">Emails cujo remetente ou assunto contenham qualquer um destes trechos são ignorados (sem gastar LLM). Vazio = processa tudo. RH, learning, convites e reuniões passam a menos que você os adicione aqui.</div>
        </div>

        <div class="field">
          <label>Comunicados e notificações (um por linha)</label>
          <textarea id="set-neverdraft" rows="4" placeholder="remetente, destinatário ou domínio, ex:&#10;comunicação interna&#10;internal communications&#10;@newsletter.haleon.com"></textarea>
          <div class="hint">Remetentes, listas ou domínios que só informam (comunicados globais, notificações). Os emails deles <b>continuam virando nota</b>, mas não ganham o to-do automático <b>"Responder"</b>. Rascunhos agora são sempre pedidos por você no tile Email.</div>
        </div>
      </div>
      <div class="tab-pane" data-pane="manutencao">
        <div class="sec">
          <div class="sec-title">Manutenção do vault</div>
          <div class="hint">Adequa as notas ao <b>00-meta/config/instructions.md</b> (move cada nota para a pasta certa e reescreve os links), atualiza as <b>Notas Relacionadas</b>, <b>refaz os índices</b> (00-meta/indices) e <b>apaga pastas vazias</b> (as categorias fixas ficam). Nos horários agendados roda <b>só nas notas novas</b>. Horários em hora do servidor.</div>
          <div class="field">
            <label>Horários agendados</label>
            <div class="times" id="times"></div>
            <div class="add-time">
              <input type="time" id="new-time" value="03:00">
              <button class="btn-sub" onclick="addTime()">+ Adicionar</button>
            </div>
            <div class="maint-info" id="maint-info"></div>
          </div>
          <button class="btn-sub" onclick="maintenanceNow(false)">🧹 Rodar agora — notas novas</button>
          <button class="btn-sub" onclick="if(confirm('Rodar a manutenção no vault inteiro? Todas as notas são conferidas contra o instructions.md (o Claude só entra em empates de categoria).'))maintenanceNow(true)">🧹 Rodar agora — vault inteiro</button>
        </div>
      </div>
      <div class="tab-pane" data-pane="avancado">
        <div class="sec">
          <div class="sec-title">ChromaDB — Avançado</div>
          <div class="hint">O índice semântico é mantido em dia automaticamente pelo watcher. Reconstrua do zero só em manutenção (ex.: troca de modelo de embeddings) ou recuperação.</div>
          <button class="btn-sub" onclick="reindexFull()">🔄 Reindexar ChromaDB (completo)</button>
        </div>
      </div>
    </div>

    <div class="modal-btns">
      <button class="btn-cancel" onclick="closeSettings()">Cancelar</button>
      <button class="btn-ok" onclick="saveSettings()">Salvar</button>
    </div>
  </div>
</div>

<script>
  var VAULT = '';
  var _times = [];

  function fmtTime(){var d=new Date();return d.getHours().toString().padStart(2,'0')+':'+d.getMinutes().toString().padStart(2,'0');}
  function getRoot(){return VAULT;}
  function autoGrow(el){el.style.height='auto';el.style.height=Math.min(el.scrollHeight,120)+'px';}
  function setBusy(on){document.getElementById('send-btn').style.display=on?'none':'flex';document.getElementById('stop-btn').style.display=on?'flex':'none';document.getElementById('input').disabled=on;}

  async function loadVault(){
    try{
      var r=await fetch('/api/vaults');var d=await r.json();
      VAULT=(d.vaults&&d.vaults[0])||'';
      document.getElementById('vault-badge').textContent=VAULT||'(sem vault)';
    }catch(e){document.getElementById('vault-badge').textContent='(erro)';}
  }

  // ── Chat ──
  // Markdown → HTML seguro (escapa HTML antes; sem dependência externa).
  function escHtml(s){return (s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');}
  function inlineMd(s){
    s=escHtml(s);
    s=s.replace(/`([^`]+)`/g,'<code>$1</code>');
    s=s.replace(/\*\*([^*]+)\*\*/g,'<strong>$1</strong>');
    s=s.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g,'<a href="$2" target="_blank" rel="noopener">$1</a>');
    return s;
  }
  // Tabela GFM: "| a | b |" + linha separadora "|---|:---:|".
  var MD_SEP=/^\\s*\\|?\\s*:?-{3,}:?\\s*(\\|\\s*:?-{3,}:?\\s*)*\\|?\\s*$/;
  function mdCells(line){
    var t=line.trim();if(t.charAt(0)==='|')t=t.slice(1);if(t.charAt(t.length-1)==='|')t=t.slice(0,-1);
    return t.split('|').map(function(c){return c.trim();});
  }
  function mdTable(head,sep,rows){
    var al=mdCells(sep).map(function(c){var l=c.charAt(0)===':',r=c.charAt(c.length-1)===':';return l&&r?'center':(r?'right':'left');});
    function cell(tag,c,i){return '<'+tag+' style="text-align:'+(al[i]||'left')+'">'+inlineMd(c)+'</'+tag+'>';}
    var h='<div class="md-table"><table><thead><tr>'+mdCells(head).map(function(c,i){return cell('th',c,i);}).join('')+'</tr></thead><tbody>';
    rows.forEach(function(r){var cs=mdCells(r);while(cs.length<al.length)cs.push('');h+='<tr>'+cs.map(function(c,i){return cell('td',c,i);}).join('')+'</tr>';});
    return h+'</tbody></table></div>';
  }
  function renderMarkdown(text){
    var lines=(text||'').split('\\n'), html=[], buf=[], listType=null, para=[], quote=[];
    function flushList(){ if(listType){html.push('<'+listType+'>'+buf.join('')+'</'+listType+'>');buf=[];listType=null;} }
    function flushPara(){ if(para.length){html.push('<p>'+para.join('<br>')+'</p>');para=[];} }
    function flushQuote(){ if(quote.length){html.push('<blockquote>'+quote.join('<br>')+'</blockquote>');quote=[];} }
    function flushAll(){ flushList();flushPara();flushQuote(); }
    for(var i=0;i<lines.length;i++){
      var line=lines[i];
      // bloco de código ```lang … ``` (```mermaid vira fluxograma desenhado)
      var fm=line.match(/^\\s*```\\s*([\\w-]*)\\s*$/);
      if(fm){
        flushAll(); var lang=(fm[1]||'').toLowerCase(), code=[], j=i+1;
        while(j<lines.length && !/^\\s*```\\s*$/.test(lines[j])){code.push(lines[j]);j++;}
        var src=code.join('\\n');
        if(lang==='mermaid'){html.push('<div class="md-diagram" title="Clique para ampliar"><pre class="mermaid">'+escHtml(src)+'</pre></div>');}
        else{html.push('<pre class="md-code"><code>'+escHtml(src)+'</code></pre>');}
        i=j; continue;
      }
      // tabela: linha com "|" seguida da linha separadora
      if(line.indexOf('|')>=0 && i+1<lines.length && MD_SEP.test(lines[i+1])){
        flushAll(); var rows=[], j=i+2;
        while(j<lines.length && lines[j].trim()!=='' && lines[j].indexOf('|')>=0){rows.push(lines[j]);j++;}
        html.push(mdTable(line,lines[i+1],rows)); i=j-1; continue;
      }
      var h=line.match(/^(#{1,6})\\s+(.*)$/), ul=line.match(/^\\s*[-*]\\s+(.*)$/), ol=line.match(/^\\s*\\d+\\.\\s+(.*)$/);
      var hr=/^\\s*([-*_])(\\s*\\1){2,}\\s*$/.test(line), bq=line.match(/^\\s*>\\s?(.*)$/);
      if(hr){ flushAll(); html.push('<hr>'); }
      else if(h){ flushAll(); var lvl=Math.min(h[1].length+2,6); html.push('<h'+lvl+'>'+inlineMd(h[2])+'</h'+lvl+'>'); }
      else if(bq){ flushList();flushPara(); quote.push(inlineMd(bq[1])); }
      else if(ul){ flushPara();flushQuote(); if(listType&&listType!=='ul')flushList(); listType='ul'; buf.push('<li>'+inlineMd(ul[1])+'</li>'); }
      else if(ol){ flushPara();flushQuote(); if(listType&&listType!=='ol')flushList(); listType='ol'; buf.push('<li>'+inlineMd(ol[1])+'</li>'); }
      else if(line.trim()===''){ flushAll(); }
      else { flushList();flushQuote(); para.push(inlineMd(line)); }
    }
    flushAll();
    return html.join('');
  }
  // ── Diagramas Mermaid (biblioteca servida pelo próprio agente) ──
  var _mmReady=false;
  function mmInit(){
    if(_mmReady)return true;if(!window.mermaid)return false;
    mermaid.initialize({startOnLoad:false,securityLevel:'strict',theme:'dark',
      flowchart:{curve:'basis',htmlLabels:true},themeVariables:{fontFamily:'Inter, sans-serif',fontSize:'13px'}});
    _mmReady=true;return true;
  }
  async function renderDiagrams(el){
    var nodes=el.querySelectorAll('pre.mermaid:not([data-processed])');if(!nodes.length)return;
    if(!mmInit())return;                       // biblioteca não carregou: fica o código
    var ok=[];
    for(var k=0;k<nodes.length;k++){
      var n=nodes[k], src=n.textContent;
      // "1. Texto" no início de um rótulo vira "lista Markdown" no Mermaid 11: troca o
      // espaço depois do número por um espaço não separável (fica igual na tela).
      var fixed=src.replace(/([\\[({]\\s*"?)(\\d+)([.)])\\s/g,'$1$2$3\\u00a0');
      var valid=false;
      try{valid=await mermaid.parse(fixed,{suppressErrors:true});}catch(e){valid=false;}
      var w=n.closest('.md-diagram');
      if(!valid){if(w){w.outerHTML='<pre class="md-code"><code>'+escHtml(src)+'</code></pre>';}continue;}
      n.textContent=fixed;ok.push(n);
    }
    if(ok.length){try{await mermaid.run({nodes:ok,suppressErrors:true});}catch(e){}}
  }
  document.addEventListener('click',function(e){
    var d=e.target.closest&&e.target.closest('.md-diagram');if(!d||!d.querySelector('svg'))return;
    var o=document.createElement('div');o.className='diagram-overlay';o.title='Clique para fechar';
    o.innerHTML='<div class="diagram-box">'+d.innerHTML+'</div>';
    o.addEventListener('click',function(){o.remove();});document.body.appendChild(o);
  });
  function appendMsg(role,content,sources){

    var chat=document.getElementById('chat');var emp=document.getElementById('chat-empty');if(emp)emp.remove();
    var div=document.createElement('div');div.className='msg '+role;
    var b=document.createElement('div');b.className='bubble';
    if(role==='agent'){ b.classList.add('md'); b.innerHTML=renderMarkdown(content); renderDiagrams(b); }
    else { b.textContent=content; }
    div.appendChild(b);
    if(sources&&sources.length){var s=document.createElement('div');s.className='sources';sources.forEach(function(x){var t=document.createElement('span');t.className='src-tag';t.textContent=x.split('/').pop();t.title=x;s.appendChild(t);});div.appendChild(s);}
    chat.appendChild(div);chat.scrollTop=chat.scrollHeight;return div;
  }
  function appendTyping(){var c=document.getElementById('chat');var e=document.getElementById('chat-empty');if(e)e.remove();var d=document.createElement('div');d.className='msg agent';d.id='typing';d.innerHTML='<div class="typing-wrap"><span></span><span></span><span></span></div>';c.appendChild(d);c.scrollTop=c.scrollHeight;}
  function removeTyping(){var e=document.getElementById('typing');if(e)e.remove();}
  function createProgPanel(){var c=document.getElementById('chat');var e=document.getElementById('chat-empty');if(e)e.remove();var d=document.createElement('div');d.className='msg agent';d.id='prog-panel';var l=document.createElement('div');l.className='prog-list';d.appendChild(l);c.appendChild(d);c.scrollTop=c.scrollHeight;return l;}
  function addProgItem(l,tool,detail){var i=document.createElement('div');i.className='prog-item';i.innerHTML='<span class="t-name">'+tool+'</span><span class="t-detail">'+(detail||'')+'</span>';l.appendChild(i);document.getElementById('chat').scrollTop=99999;}
  function removeProgPanel(){var e=document.getElementById('prog-panel');if(e)e.remove();}

  async function sendMessage(){
    var input=document.getElementById('input');var q=input.value.trim();if(!q)return;
    input.value='';input.style.height='auto';setBusy(true);appendMsg('user',q);
    var body={question:q};if(getRoot())body.vault=getRoot();
    var progList=null;
    try{
      var resp=await fetch('/api/ask/stream',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
      if(!resp.ok)throw new Error('http '+resp.status);
      progList=createProgPanel();
      var reader=resp.body.getReader();var dec=new TextDecoder();var buf='';
      while(true){var ch=await reader.read();if(ch.done)break;buf+=dec.decode(ch.value,{stream:true});var lines=buf.split('\\n');buf=lines.pop();
        for(var i=0;i<lines.length;i++){var line=lines[i];if(!line.startsWith('data: '))continue;
          try{var evt=JSON.parse(line.slice(6));
            if(evt.type==='progress'){addProgItem(progList,evt.tool,evt.detail);}
            else if(evt.type==='done'){removeProgPanel();appendMsg('agent',evt.answer,evt.sources);}
            else if(evt.type==='error'){removeProgPanel();appendMsg('agent','❌ '+evt.message);}
          }catch(e){}}}
    }catch(e){removeProgPanel();removeTyping();appendMsg('agent','❌ Erro de conexão com o agente.');}
    setBusy(false);input.focus();
  }

  async function uploadFile(file){
    appendMsg('user',(file.name.endsWith('.zip')?'🗜 ':'📄 ')+'Importando: '+file.name);appendTyping();setBusy(true);
    var form=new FormData();form.append('file',file);if(getRoot())form.append('vault',getRoot());
    try{var r=await fetch('/api/upload',{method:'POST',body:form});var d=await r.json();removeTyping();appendMsg('agent',d.answer,d.sources);}
    catch(e){removeTyping();appendMsg('agent','❌ Erro ao importar.');}
    setBusy(false);
  }
  async function promptURL(){
    var url=prompt('Cole a URL do artigo ou página:');if(!url||!url.startsWith('http'))return;
    appendMsg('user','🔗 '+url);appendTyping();setBusy(true);
    try{var r=await fetch('/api/upload-url',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url:url,vault:getRoot()})});var d=await r.json();removeTyping();appendMsg('agent',d.answer,d.sources);}
    catch(e){removeTyping();appendMsg('agent','❌ Erro ao importar URL.');}
    setBusy(false);
  }
  async function runAction(a){appendMsg('user','📅 Resumo semanal');appendTyping();setBusy(true);
    try{var r=await fetch('/api/'+a,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({vault:getRoot()})});var d=await r.json();removeTyping();appendMsg('agent',d.answer,d.sources);}
    catch(e){removeTyping();appendMsg('agent','❌ Erro ao executar ação.');}setBusy(false);}
  async function normalizeTags(){appendMsg('user','🏷️ Normalizar tags');appendTyping();setBusy(true);
    try{var r=await fetch('/api/normalize-tags',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({vault:getRoot()})});var d=await r.json();removeTyping();appendMsg('agent',d.answer,d.sources);}
    catch(e){removeTyping();appendMsg('agent','❌ Erro ao normalizar tags.');}setBusy(false);}
  async function reindex(){appendMsg('user','🔄 Reindexar ChromaDB');appendTyping();setBusy(true);
    try{var r=await fetch('/api/reindex',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({vault:getRoot()})});var d=await r.json();removeTyping();appendMsg('agent',d.answer,d.sources);}
    catch(e){removeTyping();appendMsg('agent','❌ Erro ao reindexar.');}setBusy(false);}
  async function correlate(){appendMsg('user','🔗 Correlacionar notas');appendTyping();setBusy(true);
    try{var r=await fetch('/api/correlate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({vault:getRoot()})});var d=await r.json();removeTyping();appendMsg('agent',d.answer,d.sources);}
    catch(e){removeTyping();appendMsg('agent','❌ Erro ao correlacionar.');}setBusy(false);}
  async function stopAgent(){try{await fetch('/api/stop',{method:'POST'});}catch(e){}setBusy(false);removeTyping();removeProgPanel();appendMsg('agent','⛔ Operação interrompida.');}

  // ── Settings ──
  function renderTimes(){
    var w=document.getElementById('times');w.innerHTML='';
    if(!_times.length){w.innerHTML='<span class="hint">Nenhum horário agendado.</span>';}
    _times.forEach(function(t,idx){var p=document.createElement('span');p.className='time-pill';p.innerHTML=t+' <button onclick="rmTime('+idx+')">×</button>';w.appendChild(p);});
  }
  // Horários são gravados na hora (não dependem do botão Salvar).
  async function saveTimes(){
    try{await fetch('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({reindex_times:_times})});}catch(e){}
    loadMaintInfo();
  }
  function addTime(){var t=document.getElementById('new-time').value;if(t&&_times.indexOf(t)<0){_times.push(t);_times.sort();renderTimes();saveTimes();}}
  function rmTime(i){_times.splice(i,1);renderTimes();saveTimes();}
  async function loadMaintInfo(){
    var el=document.getElementById('maint-info');if(!el)return;
    try{
      var r=await fetch('/api/maintenance/info');var d=await r.json();var L=d.last||{};
      var h='🕒 Hora do servidor: <b>'+escapeHtml(d.server_time)+'</b>'+(d.tz?' ('+escapeHtml(d.tz)+')':'')+
            ' · Próxima execução: <b>'+(d.next?escapeHtml(d.next):'nenhuma agendada')+'</b>';
      if(d.running){h+='<br>⏳ Uma manutenção está rodando agora.';}
      if(L.at){
        h+='<br>'+(L.ok?'✅':'❌')+' Última: <b>'+escapeHtml(fmtD(L.at,true))+'</b> ('+escapeHtml(L.trigger||'')+(L.full?', vault inteiro':'')+')';
        if(L.summary){h+=' — '+escapeHtml(L.summary);}
      }else{h+='<br>Nenhuma execução registrada ainda.';}
      el.innerHTML=h;
    }catch(e){el.textContent='';}
  }
  async function openSettings(){
    try{var r=await fetch('/api/settings');var d=await r.json();document.getElementById('set-model').value=d.model||'sonnet';document.getElementById('set-poll').value=d.poll_seconds||300;document.getElementById('set-skip').value=(d.skip_patterns||[]).join('\\n');document.getElementById('set-neverdraft').value=(d.never_draft||[]).join('\\n');_times=(d.reindex_times||[]).slice();}
    catch(e){_times=[];}
    renderTimes();loadMaintInfo();var _t='geral';try{_t=localStorage.getItem('settingsTab')||'geral';}catch(e){}setTab(_t);document.getElementById('settings-modal').classList.add('open');
  }
  function setTab(name){
    document.querySelectorAll('#settings-modal .tab').forEach(function(t){t.classList.toggle('on',t.dataset.tab===name);});
    document.querySelectorAll('#settings-modal .tab-pane').forEach(function(p){p.classList.toggle('on',p.dataset.pane===name);});
    try{localStorage.setItem('settingsTab',name);}catch(e){}
  }
  function closeSettings(){document.getElementById('settings-modal').classList.remove('open');}
  async function saveSettings(){
    var skip=document.getElementById('set-skip').value.split('\\n').map(function(s){return s.trim();}).filter(function(s){return s;});
    var nd=document.getElementById('set-neverdraft').value.split('\\n').map(function(s){return s.trim();}).filter(function(s){return s;});
    var body={model:document.getElementById('set-model').value,reindex_times:_times,poll_seconds:parseInt(document.getElementById('set-poll').value)||300,skip_patterns:skip,never_draft:nd};
    try{await fetch('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});}catch(e){}
    closeSettings();appendMsg('agent','⚙️ Configurações salvas. Modelo: '+body.model+(body.reindex_times.length?(' · reindex: '+body.reindex_times.join(', ')):''));
  }
  async function maintenanceNow(full){
    closeSettings();appendMsg('user',full?'🧹 Manutenção do vault — vault inteiro':'🧹 Manutenção do vault — notas novas');
    try{var r=await fetch('/api/maintenance',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({vault:getRoot(),full:!!full})});var d=await r.json();
      if(d.running){pollMaint();}else{appendMsg('agent',d.answer,d.sources);}}
    catch(e){appendMsg('agent','❌ Erro na manutenção.');}
  }
  // Acompanha a manutenção numa única bolha, atualizada a cada 4s.
  var _maintTimer=null;
  function pollMaint(){
    if(_maintTimer)clearInterval(_maintTimer);
    var msg=appendMsg('agent','⏳ Manutenção em andamento…');var b=msg.querySelector('.bubble');
    async function tick(){
      try{var r=await fetch('/api/maintenance/status');var d=await r.json();
        var txt=d.running?('⏳ **Manutenção em andamento…**\\n\\n'+(d.text||'')):(d.text||'Manutenção finalizada.');
        b.innerHTML=renderMarkdown(txt);
        if(!d.running){clearInterval(_maintTimer);_maintTimer=null;}
      }catch(e){}
    }
    tick();_maintTimer=setInterval(tick,4000);
  }
  async function reindexFull(){closeSettings();reindex();}
  async function _reorg(apply){
    closeSettings();
    appendMsg('user', apply ? '✅ Organizar vault (aplicar)' : '🗂 Organizar vault (simular)');
    appendTyping(); setBusy(true);
    try{var r=await fetch('/api/reorg',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({vault:getRoot(),apply:apply})});
      if(!r.ok){var t=await r.text();removeTyping();appendMsg('agent','❌ Erro '+r.status+': '+t.slice(0,300));setBusy(false);return;}
      var d=await r.json();removeTyping();var m=appendMsg('agent',d.answer,d.sources);
      if(apply&&d.running){pollReorg();}}
    catch(e){removeTyping();appendMsg('agent','❌ Erro de conexão/timeout ao organizar: '+e);}
    setBusy(false);
  }
  // Acompanha a organização em andamento numa única bolha, atualizada a cada 5s.
  var _reorgTimer=null;
  function pollReorg(){
    if(_reorgTimer)clearInterval(_reorgTimer);
    var msg=appendMsg('agent','⏳ Organizando…');var b=msg.querySelector('.bubble');
    async function tick(){
      try{var r=await fetch('/api/reorg/status');var d=await r.json();
        var head=d.running?'⏳ **Organizando o vault…**':('🗂 **Organização '+(d.result||'finalizada')+'**');
        b.innerHTML=renderMarkdown(head+'\\n\\n'+(d.text||''));
        if(!d.running){clearInterval(_reorgTimer);_reorgTimer=null;}
      }catch(e){}
    }
    tick();_reorgTimer=setInterval(tick,5000);
  }
  function reorgSim(){ _reorg(false); }
  function reorgApply(){ if(confirm('Aplicar a organização? Isso move as notas e reescreve os wiki links. Recomendo simular antes.')) _reorg(true); }

  // ── Utilidades ──
  function escapeHtml(s){var d=document.createElement('div');d.textContent=s||'';return d.innerHTML;}
  // Abre o email: protocolo próprio (obsmail:/outlook:) é entregue ao handler do
  // Windows via window.location (gesto do usuário, sem abrir aba); http abre em nova aba.
  function openMailLink(url){
    if(/^https?:/i.test(url)){window.open(url,'_blank','noopener');return;}
    window.location.href=url;
  }
  // "2026-11-27 10:14:58" → "27/11" (ou "27/11 10:14" com hora)
  function fmtD(s,withTime){
    if(!s)return '';var p=String(s).slice(0,10).split('-');if(p.length<3)return s;
    var out=p[2]+'/'+p[1];if(withTime&&String(s).length>=16)out+=' '+String(s).slice(11,16);return out;
  }
  function todayIso(){var d=new Date();return d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');}
  function mailLinkHtml(url){return url?('<a class="todo-link" href="'+escapeHtml(url)+'" onclick="openMailLink(this.href);return false;" title="Abrir no Outlook">📧 abrir</a>'):'';}

  // ── To-dos (tile) ──
  var todoHistory=false;
  var PRIO={alta:{t:'Alta',c:'p-alta'},media:{t:'Média',c:'p-media'},baixa:{t:'Baixa',c:'p-baixa'}};
  var NEXTP={'':'alta',alta:'media',media:'baixa',baixa:''};
  function todoSort(){try{return localStorage.getItem('todoSort')||'created';}catch(e){return 'created';}}
  function setTodoSort(v){try{localStorage.setItem('todoSort',v);}catch(e){}loadTodos();}
  function setChip(btn,p){btn.dataset.p=p||'';btn.className='prio-chip '+(PRIO[p]?PRIO[p].c:'p-none');btn.textContent=PRIO[p]?PRIO[p].t:'+ prioridade';btn.title='Clique para mudar a prioridade';}
  async function cyclePrio(btn,id){
    var nx=NEXTP[btn.dataset.p||''];setChip(btn,nx);
    try{await fetch('/api/todos/'+id,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({priority:nx})});}catch(e){}
    if(todoSort()==='priority'){loadTodos();}
  }
  function toggleTodoHistory(){
    todoHistory=!todoHistory;
    var b=document.getElementById('todo-hist-btn');if(b)b.classList.toggle('on',todoHistory);
    var s=document.getElementById('todo-sort');if(s)s.style.display=todoHistory?'none':'';
    loadTodos();
  }
  async function loadTodos(){
    if(todoHistory){return loadTodoHistory();}
    try{
      var sort=todoSort();var sel=document.getElementById('todo-sort');if(sel)sel.value=sort;
      var r=await fetch('/api/todos?status=open&sort='+sort+'&vault='+encodeURIComponent(getRoot()));var d=await r.json();
      var body=document.getElementById('todo-body');var cnt=document.getElementById('todo-count');
      var todos=d.todos||[];cnt.textContent=todos.length;
      if(!todos.length){body.innerHTML='<div class="tile-empty"><div class="big">✅</div>Nenhuma tarefa aberta. Tarefas extraídas dos seus emails aparecem aqui.</div>';return;}
      body.innerHTML='';var today=todayIso();
      todos.forEach(function(t){
        var div=document.createElement('div');div.className='todo-item';div.id='todo'+t.id;
        var due='';
        if(t.due){due=' · <span class="due'+(t.due<today?' late':'')+'">prazo '+fmtD(t.due)+'</span>';}
        div.innerHTML=
          '<button class="todo-check" onclick="doneTodo('+t.id+',this)" title="Concluir">✓</button>'+
          '<div class="todo-main"><div class="todo-title">'+escapeHtml(t.title)+'</div>'+
          '<div class="todo-meta"><button class="prio-chip" onclick="cyclePrio(this,'+t.id+')"></button>'+
          ' incluído '+fmtD(t.created_at)+due+' '+mailLinkHtml(t.link)+'</div></div>';
        setChip(div.querySelector('.prio-chip'),t.priority||'');
        body.appendChild(div);
      });
    }catch(e){}
  }
  async function loadTodoHistory(){
    try{
      var r=await fetch('/api/todos?status=done&vault='+encodeURIComponent(getRoot()));var d=await r.json();
      var body=document.getElementById('todo-body');var cnt=document.getElementById('todo-count');
      var todos=d.todos||[];cnt.textContent=d.open||0;
      body.innerHTML='<div class="hist-bar">🕑 Concluídas ('+todos.length+') — toque no relógio para voltar</div>';
      if(!todos.length){body.innerHTML+='<div class="tile-empty"><div class="big">🕑</div>Nenhuma tarefa concluída ainda.</div>';return;}
      todos.forEach(function(t){
        var div=document.createElement('div');div.className='todo-item done';div.id='todo'+t.id;
        div.innerHTML=
          '<div class="todo-main"><div class="todo-title">'+escapeHtml(t.title)+'</div>'+
          '<div class="todo-meta">incluído '+fmtD(t.created_at)+' · concluído '+fmtD(t.done_at)+'</div></div>'+
          '<button class="todo-restore" onclick="restoreTodo('+t.id+')" title="Restaurar">↩︎</button>';
        body.appendChild(div);
      });
    }catch(e){}
  }
  async function doneTodo(id,el){
    el.disabled=true;
    try{await fetch('/api/todos/'+id,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({status:'done'})});
      var item=document.getElementById('todo'+id);if(item){item.style.opacity='.4';setTimeout(function(){item.remove();var c=document.getElementById('todo-count');c.textContent=Math.max(0,(parseInt(c.textContent)||1)-1);},300);}
    }catch(e){el.disabled=false;}
  }
  async function restoreTodo(id){
    try{await fetch('/api/todos/'+id,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({status:'open'})});
      var item=document.getElementById('todo'+id);if(item){item.style.opacity='.4';setTimeout(function(){item.remove();},300);}
      var c=document.getElementById('todo-count');c.textContent=(parseInt(c.textContent)||0)+1;
    }catch(e){}
  }

  // ── Email (tile): lista de emails + rascunho sob demanda ──
  var _draftEdits={};var _emailFast=null;
  function emailBusy(list){return list.some(function(e){return e.draft_status==='waiting'||e.draft_status==='generating';});}
  function scheduleEmails(list){
    if(_emailFast){clearTimeout(_emailFast);_emailFast=null;}
    if(emailBusy(list)){_emailFast=setTimeout(loadEmails,3000);}   // atualiza rápido enquanto gera
  }
  async function loadEmails(){
    try{
      var r=await fetch('/api/emails?vault='+encodeURIComponent(getRoot()));var d=await r.json();
      var list=d.emails||[];
      document.getElementById('email-count').textContent=list.length;
      var a=document.activeElement;
      if(a&&a.classList&&a.classList.contains('c-draft')){scheduleEmails(list);return;}  // não atrapalha quem está editando
      var body=document.getElementById('email-body');
      if(!list.length){body.innerHTML='<div class="tile-empty"><div class="big">📧</div>Os emails processados aparecem aqui. Em cada um você pode gerar um rascunho de resposta.</div>';scheduleEmails(list);return;}
      body.innerHTML='';
      list.forEach(function(e){body.appendChild(emailCard(e));});
      scheduleEmails(list);
    }catch(err){}
  }
  function emailCard(e){
    var c=document.createElement('div');c.className='card mail';c.dataset.id=e.msg_id;
    var st=e.draft_status||'';var link=mailLinkHtml(e.web_link);
    var html='<div class="c-top"><span class="mail-from">'+escapeHtml(e.sender||'?')+'</span><span>'+fmtD(e.email_date,true)+'</span></div>'+
             '<div class="c-title">'+escapeHtml(e.subject||'(sem assunto)')+'</div>';
    if(e.draft_id){
      var val=(_draftEdits[e.draft_id]!==undefined)?_draftEdits[e.draft_id]:(e.draft_body||'');
      html+='<textarea class="c-draft" id="dft'+e.draft_id+'" rows="7" oninput="_draftEdits['+e.draft_id+']=this.value">'+escapeHtml(val)+'</textarea>'+
            '<div class="c-actions">'+link+'<span class="sp"></span>'+
            '<button class="c-btn ok" onclick="copyDraft('+e.draft_id+',this)">📋 Copiar</button>'+
            '<button class="c-btn" onclick="emailDraft(this,false)">🔄 Refazer</button>'+
            '<button class="c-btn" onclick="emailDiscard(this,'+e.draft_id+')">Descartar</button></div>';
    }else if(st==='waiting'){
      html+='<div class="mail-st">⏳ Buscando o email completo no Outlook do seu PC… <button class="lnk" onclick="emailDraft(this,true)">gerar só pela nota</button></div>'+
            '<div class="c-actions">'+link+'</div>';
    }else if(st==='generating'){
      html+='<div class="mail-st">✍️ Escrevendo o rascunho…</div><div class="c-actions">'+link+'</div>';
    }else{
      if(st==='error'){html+='<div class="mail-st err">⚠️ '+escapeHtml(e.draft_error||'erro')+' <button class="lnk" onclick="emailDraft(this,true)">gerar pela nota</button></div>';}
      html+='<div class="c-actions">'+link+'<span class="sp"></span><button class="c-btn ok" onclick="emailDraft(this,false)">✍️ '+(st==='error'?'Tentar de novo':'Gerar rascunho')+'</button></div>';
    }
    c.innerHTML=html;return c;
  }
  async function emailDraft(btn,fromNote){
    var id=btn.closest('.mail').dataset.id;btn.disabled=true;
    try{await fetch('/api/emails/draft',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({vault:getRoot(),msg_id:id,from_note:!!fromNote})});}catch(e){}
    loadEmails();
  }
  async function emailDiscard(btn,draftId){
    var id=btn.closest('.mail').dataset.id;delete _draftEdits[draftId];
    try{await fetch('/api/emails/discard',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({vault:getRoot(),msg_id:id})});}catch(e){}
    loadEmails();
  }
  // Rascunho (texto puro) → HTML de email: parágrafos e linhas "• " viram lista real
  // no Outlook. A área de transferência leva os dois formatos (HTML + texto puro).
  function draftHtml(t){
    var lines=String(t||'').split('\\n'),out=[],para=[],inList=false;
    function flushPara(){if(para.length){out.push('<p style="margin:0 0 10px 0">'+para.join('<br>')+'</p>');para=[];}}
    function closeList(){if(inList){out.push('</ul>');inList=false;}}
    lines.forEach(function(l){
      var tl=l.trim();
      if(tl===''){flushPara();closeList();return;}
      if(tl.indexOf('• ')===0){flushPara();if(!inList){out.push('<ul style="margin:0 0 10px 0;padding-left:22px">');inList=true;}out.push('<li>'+escapeHtml(tl.slice(2))+'</li>');return;}
      closeList();para.push(escapeHtml(l));
    });
    flushPara();closeList();
    return '<div style="font-family:Aptos,Calibri,Arial,sans-serif;font-size:11pt">'+out.join('')+'</div>';
  }
  async function copyDraft(id,btn){
    var ta=document.getElementById('dft'+id);if(!ta)return;
    var txt=ta.value,ok=false;
    try{
      if(window.ClipboardItem&&navigator.clipboard&&navigator.clipboard.write){
        await navigator.clipboard.write([new ClipboardItem({
          'text/plain':new Blob([txt],{type:'text/plain'}),
          'text/html':new Blob([draftHtml(txt)],{type:'text/html'})})]);
        ok=true;
      }
    }catch(e){}
    if(!ok){try{await navigator.clipboard.writeText(txt);ok=true;}catch(e){}}
    if(!ok){ta.select();document.execCommand('copy');}
    var o=btn.textContent;btn.textContent='✅ Copiado';setTimeout(function(){btn.textContent=o;},1500);
  }

  document.addEventListener('keydown',function(e){if(e.key==='Escape'){closeSettings();}});
  loadVault();
  loadTodos(); loadEmails();
  setInterval(function(){loadTodos();loadEmails();}, 15000);  // refresh "live" a cada 15s
</script>
</body>
</html>
"""


# ── Rotas ────────────────────────────────────────────────────────────────────
@app.route("/")
def index():
    return render_template_string(HTML)


@app.route("/api/vaults", methods=["GET"])
def api_vaults():
    vaults = get_vaults()
    log.info(f"api_vaults: {vaults}")
    return jsonify({"vaults": vaults})


@app.route("/api/vault-stats", methods=["GET"])
def api_vault_stats():
    """Diagnóstico: contagem de notas no disco por vault."""
    vault = request.args.get("vault") or None
    try:
        vaults = [vault] if vault else vault_fs.get_vaults()
        out = {}
        for v in vaults:
            ids = vault_fs.list_notes(v)
            out[v] = {"active_notes": len(ids), "active_note_ids": ids}
        return jsonify(out)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/ask", methods=["POST"])
def api_ask():
    """Endpoint síncrono (compatibilidade). Retorna JSON quando o agente termina."""
    data        = request.get_json()
    question    = data.get("question", "").strip()
    collections = data.get("collections")
    vault       = data.get("vault") or None
    if not question:
        return jsonify({"error": "question obrigatório"}), 400
    result = ask(question, collections, vault=vault)
    return jsonify(result)


@app.route("/api/ask/stream", methods=["POST"])
def api_ask_stream():
    """Endpoint SSE: emite eventos de progresso enquanto o agente trabalha."""
    data        = request.get_json()
    question    = (data or {}).get("question", "").strip()
    collections = (data or {}).get("collections")
    vault       = (data or {}).get("vault") or None

    if not question:
        def _err():
            yield f"data: {json.dumps({'type': 'error', 'message': 'question obrigatório'})}\n\n"
        return Response(stream_with_context(_err()), mimetype="text/event-stream")

    q: queue.Queue = queue.Queue()
    _SENTINEL = object()

    def _on_progress(event: dict):
        """Callback chamado pelo agente a cada tool call."""
        tool   = event.get("tool", "")
        args   = event.get("args", {})
        preview = event.get("result_preview", "")

        # Monta detalhe legível por tool
        if tool == "move_note":
            detail = f"{args.get('source_id', '')} → {args.get('dest_id', '')}"
        elif tool == "add_tags":
            tags = args.get("tags", [])
            detail = f"{args.get('note_id', '')} +{tags}"
        elif tool == "delete_note":
            detail = args.get("note_id", "")
        elif tool == "create_note":
            detail = args.get("path", "")
        elif tool == "edit_note":
            detail = args.get("note_id", "")
        elif tool == "search_vault":
            detail = args.get("query", "")[:80]
        elif tool == "read_note":
            detail = args.get("note_id", "")
        elif tool == "ensure_settings":
            detail = f"vault={args.get('vault', '')}"
        else:
            detail = preview[:120] if preview else ""

        q.put({"type": "progress", "tool": tool, "detail": detail})

    def _run_agent():
        try:
            result = ask(question, collections, vault=vault, on_progress=_on_progress)
            q.put({"type": "done", "answer": result.get("answer", ""), "sources": result.get("sources", [])})
        except Exception as e:
            q.put({"type": "error", "message": str(e)})
        finally:
            q.put(_SENTINEL)

    thread = threading.Thread(target=_run_agent, daemon=True)
    thread.start()

    def _generate():
        while True:
            try:
                item = q.get(timeout=30)  # verifica a cada 30s
            except queue.Empty:
                # Agente ainda rodando — envia keepalive para não fechar a conexão
                if thread.is_alive():
                    yield ": keepalive\n\n"
                    continue
                # Thread morreu sem enviar sentinel — erro silencioso
                yield f"data: {json.dumps({'type': 'error', 'message': 'agente encerrou inesperadamente'})}\n\n"
                break
            if item is _SENTINEL:
                break
            yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"

    return Response(
        stream_with_context(_generate()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.route("/api/analyze/stream", methods=["POST"])
def api_analyze_stream():
    """Extrai texto do arquivo enviado e passa para o agente analisar via SSE."""
    from agent import _extract_text_from_file, ask as agent_ask

    if "file" not in request.files:
        def _err():
            yield f"data: {json.dumps({'type':'error','message':'arquivo obrigatório'})}\n\n"
        return Response(stream_with_context(_err()), mimetype="text/event-stream")

    f        = request.files["file"]
    question = request.form.get("question", "").strip()
    vault    = request.form.get("vault") or None
    content  = f.read()

    try:
        raw_text = _extract_text_from_file(f.filename, content)
    except Exception as e:
        def _err():
            yield f"data: {json.dumps({'type':'error','message':f'Erro ao extrair texto: {e}'})}\n\n"
        return Response(stream_with_context(_err()), mimetype="text/event-stream")

    if not raw_text.strip():
        def _err():
            yield f"data: {json.dumps({'type':'error','message':'Não foi possível extrair texto do arquivo.'})}\n\n"
        return Response(stream_with_context(_err()), mimetype="text/event-stream")

    instruction = (
        f"O usuário enviou o arquivo **{f.filename}** com o seguinte conteúdo:\n\n"
        f"```\n{raw_text[:12000]}\n```\n\n"
    )
    if question:
        instruction += f"Pergunta do usuário: {question}"
    else:
        instruction += (
            "Analise este documento e forneça:\n"
            "1. Resumo dos pontos principais\n"
            "2. Insights relevantes\n"
            "3. Possíveis conexões com notas do vault (use search_vault para verificar)\n"
            "4. Sugestão de onde salvar no vault caso o usuário queira"
        )

    q: queue.Queue = queue.Queue()
    _SENTINEL = object()

    def _on_progress(event: dict):
        tool   = event.get("tool", "")
        args   = event.get("args", {})
        detail = args.get("query", args.get("note_id", ""))[:80]
        q.put({"type": "progress", "tool": tool, "detail": detail})

    def _run():
        try:
            result = agent_ask(instruction, vault=vault, on_progress=_on_progress)
            q.put({"type": "done", "answer": result.get("answer", ""), "sources": result.get("sources", [])})
        except Exception as e:
            q.put({"type": "error", "message": str(e)})
        finally:
            q.put(_SENTINEL)

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()

    def _generate():
        while True:
            try:
                item = q.get(timeout=30)
            except queue.Empty:
                if thread.is_alive():
                    yield ": keepalive\n\n"
                    continue
                yield f"data: {json.dumps({'type':'error','message':'agente encerrou inesperadamente'})}\n\n"
                break
            if item is _SENTINEL:
                break
            yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"

    return Response(
        stream_with_context(_generate()),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.route("/api/stop", methods=["POST"])
def api_stop():
    stop_agent()
    try:
        import organizer
        organizer.cancel()
    except Exception:
        pass
    return jsonify({"status": "stopped"})


@app.route("/api/normalize-tags", methods=["POST"])
def api_normalize_tags():
    data  = request.get_json(silent=True) or {}
    vault = data.get("vault") or None
    return jsonify(normalize_tags(vault=vault))


@app.route("/api/reindex", methods=["POST"])
def api_reindex():
    """Reconstrói os índices ChromaDB do zero (re-embeda todas as notas)."""
    data  = request.get_json(silent=True) or {}
    vault = data.get("vault") or None
    return jsonify(reindex_vault(vault=vault))


@app.route("/api/correlate", methods=["POST"])
def api_correlate():
    """Analisa correlações via ChromaDB e adiciona ## Notas Relacionadas nas notas."""
    data  = request.get_json(silent=True) or {}
    vault = data.get("vault") or None
    return jsonify(vault_review(vault=vault))


@app.route("/api/weekly", methods=["POST"])
def api_weekly():
    data = request.get_json(silent=True) or {}
    return jsonify(weekly_summary(vault=data.get("vault") or None))



@app.route("/api/purge", methods=["POST"])
def api_purge():
    data        = request.get_json(silent=True) or {}
    keep_prefix = data.get("keep_prefix") or None
    vault       = data.get("vault") or None
    return jsonify(purge_vault(keep_prefix=keep_prefix, db=vault))


@app.route("/api/meeting", methods=["POST"])
def api_meeting():
    data    = request.get_json()
    note_id = data.get("note_id", "").strip()
    vault   = data.get("vault") or None
    if not note_id:
        return jsonify({"error": "note_id obrigatório"}), 400
    return jsonify(summarize_meeting(note_id, vault=vault))


@app.route("/api/upload", methods=["POST"])
def api_upload():
    if "file" not in request.files:
        return jsonify({"error": "arquivo obrigatório"}), 400
    f     = request.files["file"]
    vault = request.form.get("vault") or None
    content = f.read()
    if not content:
        return jsonify({"error": "arquivo vazio"}), 400
    if f.filename.lower().endswith(".zip"):
        return jsonify(ingest_zip(content, vault=vault))
    return jsonify(ingest_file(f.filename, content, vault=vault))


@app.route("/api/upload-url", methods=["POST"])
def api_upload_url():
    data = request.get_json()
    url   = (data or {}).get("url", "").strip()
    vault = (data or {}).get("vault") or None
    if not url:
        return jsonify({"error": "url obrigatória"}), 400
    result = ingest_url(url, vault=vault)
    return jsonify(result)


@app.route("/api/notes/tree")
def api_notes_tree():
    """Retorna a árvore de arquivos do vault como JSON (lida do disco)."""
    vault = request.args.get("vault") or None
    try:
        note_ids = vault_fs.list_notes(vault) if vault else (
            vault_fs.list_notes(vault_fs.get_vaults()[0]) if vault_fs.get_vaults() else []
        )

        def _build(node, path=""):
            items = []
            for name, children in sorted(node.items()):
                full = (path + "/" + name).lstrip("/")
                if children is None:
                    items.append({"name": name, "type": "file", "id": full})
                else:
                    items.append({"name": name, "type": "folder", "children": _build(children, full)})
            return items

        tree: dict = {}
        for nid in note_ids:
            parts = nid.split("/")
            node = tree
            for part in parts[:-1]:
                node = node.setdefault(part, {})
            node[parts[-1]] = None

        return jsonify({"tree": _build(tree)})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/note/read")
def api_note_read():
    """Lê o conteúdo de uma nota pelo seu ID."""
    note_id = request.args.get("note_id", "").strip()
    vault   = request.args.get("vault") or None
    if not note_id:
        return jsonify({"error": "note_id obrigatório"}), 400
    content = tool_read_note(note_id, db=vault)
    return jsonify({"note_id": note_id, "content": content})


@app.route("/api/generate", methods=["POST"])
def api_generate():
    data     = request.get_json(silent=True) or {}
    topic    = data.get("topic", "").strip()
    template = data.get("template", "relatorio")
    vault    = data.get("vault") or None
    if not topic:
        return jsonify({"error": "topic obrigatório"}), 400
    return jsonify(generate_output(topic, template, vault=vault))


# Chave para os endpoints máquina-a-máquina (coletor de email/Teams). Como o
# agente fica exposto na internet, estes endpoints exigem a chave configurada.
AGENT_API_KEY = os.environ.get("AGENT_API_KEY", "")


def _machine_auth():
    """(ok, resposta_de_erro). Endpoints máquina-a-máquina exigem AGENT_API_KEY."""
    if not AGENT_API_KEY:
        return False, (jsonify({"error": "AGENT_API_KEY não configurada no servidor"}), 503)
    if request.headers.get("X-Api-Key") != AGENT_API_KEY:
        return False, (jsonify({"error": "unauthorized"}), 401)
    return True, None


@app.route("/internal/embed", methods=["POST"])
def internal_embed():
    """Embeddings para o watcher (que não carrega o modelo). Exige AGENT_API_KEY:
    o túnel do Cloudflare também chega como localhost, então IP não basta."""
    ok, err = _machine_auth()
    if not ok:
        return err
    from core import embedder
    data = request.get_json(silent=True) or {}
    texts = data.get("texts")
    if (not isinstance(texts, list) or not texts or len(texts) > embedder.MAX_TEXTS_PER_REQUEST
            or not all(isinstance(t, str) for t in texts)):
        return jsonify({"error": "texts: lista de 1..256 strings"}), 400
    try:
        return jsonify({"embeddings": embedder.embed_local(texts)})
    except Exception as e:
        log.error(f"[embed] erro: {e}")
        return jsonify({"error": str(e)}), 500


@app.route("/api/processed", methods=["GET"])
def api_processed():
    """IDs já processados de uma fonte (o coletor usa p/ mandar só os novos)."""
    ok, err = _machine_auth()
    if not ok:
        return err
    from core import state
    source = request.args.get("source", "outlook")
    since  = request.args.get("since") or None
    return jsonify({"ids": state.processed_ids(source, since=since)})


@app.route("/api/collector-config", methods=["GET"])
def api_collector_config():
    """Config que o coletor lê (intervalo editável nas Settings do agente)."""
    ok, err = _machine_auth()
    if not ok:
        return err
    s = app_settings.get_settings()
    return jsonify({"poll_seconds": s.get("poll_seconds", 300),
                    "backfill_days": s.get("backfill_days", 0),
                    "skip_patterns": s.get("skip_patterns", [])})


@app.route("/api/ingest-email", methods=["POST"])
def api_ingest_email():
    ok, err = _machine_auth()
    if not ok:
        return err
    data = request.get_json(silent=True) or {}
    if not (data.get("subject") or data.get("body")):
        return jsonify({"error": "subject/body obrigatórios"}), 400
    # Apenas enfileira (rápido) — o worker destila em background, sem timeout de proxy.
    res = ingest_email(
        subject=data.get("subject", ""), sender=data.get("from", ""),
        date=data.get("date", ""), body=data.get("body", ""),
        msg_id=data.get("msg_id", ""), web_link=data.get("web_link", ""),
        vault=data.get("vault") or None,
        to=data.get("to", ""), cc=data.get("cc", ""), me=data.get("me", ""),
        from_email=data.get("from_email", ""), to_emails=data.get("to_emails", ""),
        cc_emails=data.get("cc_emails", ""), me_email=data.get("me_email", ""),
        direction=data.get("direction", "in"),
    )
    return jsonify(res), 202


@app.route("/api/ingest-event", methods=["POST"])
def api_ingest_event():
    ok, err = _machine_auth()
    if not ok:
        return err
    data = request.get_json(silent=True) or {}
    if not data.get("subject"):
        return jsonify({"error": "subject obrigatório"}), 400
    res = enqueue_event(
        subject=data.get("subject", ""), start=data.get("start", ""), end=data.get("end", ""),
        organizer=data.get("organizer", ""), location=data.get("location", ""),
        attendees=data.get("attendees", ""), body=data.get("body", ""),
        event_id=data.get("event_id", ""), web_link=data.get("web_link", ""),
        vault=data.get("vault") or None,
    )
    return jsonify(res), 202


@app.route("/api/queue", methods=["GET"])
def api_queue():
    ok, err = _machine_auth()
    if not ok:
        return err
    from core import state
    return jsonify({"pending": state.queue_len()})


@app.route("/api/rebuild-indices", methods=["POST"])
def api_rebuild_indices():
    """Atualiza SÓ os índices MOC do Obsidian (não mexe no ChromaDB)."""
    data  = request.get_json(silent=True) or {}
    vault = data.get("vault") or None
    return jsonify(rebuild_indices(vault=vault))


@app.route("/api/maintenance", methods=["POST"])
def api_maintenance():
    """Manutenção do Obsidian em background (incremental; full=true processa tudo).
    A UI acompanha por /api/maintenance/status."""
    from agent import start_maintenance
    data  = request.get_json(silent=True) or {}
    vault = data.get("vault") or None
    return jsonify(start_maintenance(vault=vault, full=bool(data.get("full"))))


@app.route("/api/maintenance/info", methods=["GET"])
def api_maintenance_info():
    from agent import maintenance_info
    return jsonify(maintenance_info())


@app.route("/api/maintenance/status", methods=["GET"])
def api_maintenance_status():
    from agent import maintenance_status
    return jsonify(maintenance_status())


@app.route("/api/reorg/status", methods=["GET"])
def api_reorg_status():
    import organizer
    return jsonify(organizer.status())


@app.route("/api/reorg", methods=["POST"])
def api_reorg():
    """Organiza as pastas conforme 00-meta/config/instructions.md (Chroma roteia, LLM desempata).
    apply=false → simula; apply=true → move e reescreve os wiki links."""
    data   = request.get_json(silent=True) or {}
    vault  = data.get("vault") or None
    apply_ = bool(data.get("apply"))
    try:
        import organizer
        from agent import _vault as _resolve_vault
        return jsonify(organizer.reorg(_resolve_vault(vault), apply=apply_))
    except Exception as e:
        import traceback
        log.error(f"/api/reorg erro: {e}\n{traceback.format_exc()}")
        return jsonify({"answer": f"❌ Erro ao organizar: {e}", "moves": [], "sources": []})


@app.route("/api/todos", methods=["GET", "POST"])
def api_todos():
    from core import state
    from agent import _vault as _resolve_vault
    v = _resolve_vault(request.args.get("vault") or (request.get_json(silent=True) or {}).get("vault") or None)
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        tid = state.add_todo(v, data.get("title", ""), due=data.get("due", ""), source="manual")
        return jsonify({"id": tid})
    status = request.args.get("status")  # open|done|None(todos)
    sort = request.args.get("sort", "created")  # created|due|priority
    return jsonify({"todos": state.list_todos(v, status=status, sort=sort),
                    "open": state.count_todos(v, "open")})


@app.route("/api/todos/<int:todo_id>", methods=["POST"])
def api_todo_update(todo_id):
    from core import state
    data = request.get_json(silent=True) or {}
    if "priority" in data:                 # prioridade é definida pelo usuário na tela
        state.set_todo_priority(todo_id, data.get("priority") or "")
    if "status" in data or "priority" not in data:
        status = data.get("status", "done")
        state.set_todo_status(todo_id, "done" if status == "done" else "open")
    return jsonify({"ok": True})


@app.route("/api/emails", methods=["GET"])
def api_emails():
    """Lista do tile Email (metadados + rascunho, se houver)."""
    from core import state
    from agent import _vault as _resolve_vault
    v = _resolve_vault(request.args.get("vault") or None)
    limit = min(int(request.args.get("limit", 60) or 60), 200)
    return jsonify({"emails": state.list_emails(v, limit=limit)})


@app.route("/api/emails/draft", methods=["POST"])
def api_email_draft():
    """Pede o rascunho de um email. from_note=true gera só com a nota (PC desligado)."""
    from agent import request_email_draft
    data = request.get_json(silent=True) or {}
    return jsonify(request_email_draft(data.get("vault") or None, data.get("msg_id", ""),
                                       from_note=bool(data.get("from_note"))))


@app.route("/api/emails/discard", methods=["POST"])
def api_email_discard():
    from core import state
    from agent import _vault as _resolve_vault
    data = request.get_json(silent=True) or {}
    state.discard_email_drafts(_resolve_vault(data.get("vault") or None), data.get("msg_id", ""))
    return jsonify({"ok": True})


@app.route("/api/email-requests", methods=["GET"])
def api_email_requests():
    """(collector) Emails cujo rascunho foi pedido e que ele deve buscar no Outlook."""
    ok, err = _machine_auth()
    if not ok:
        return err
    from core import state
    return jsonify({"requests": state.pending_email_requests()})


@app.route("/api/email-body", methods=["POST"])
def api_email_body():
    """(collector) Entrega o email completo pedido. O corpo NÃO é gravado: só vai ao LLM."""
    ok, err = _machine_auth()
    if not ok:
        return err
    from agent import receive_email_body
    data = request.get_json(silent=True) or {}
    return jsonify(receive_email_body(data.get("vault") or None, data.get("msg_id", ""),
                                      found=bool(data.get("found")), full_email=data.get("full_email", ""),
                                      error=data.get("error", "")))


@app.route("/api/drafts", methods=["GET"])
def api_drafts():
    from core import state
    from agent import _vault as _resolve_vault
    v = _resolve_vault(request.args.get("vault") or None)
    # Rascunhos pendentes de remetentes que estão (ou entraram depois) na lista
    # "nunca gerar rascunho" somem do tile.
    try:
        n = state.dismiss_drafts_matching(v, app_settings.get_settings().get("never_draft", []))
        if n:
            log.info(f"[draft] {n} rascunho(s) descartado(s) pela lista 'nunca gerar rascunho'")
    except Exception as e:
        log.warning(f"[draft] limpeza pela lista falhou: {e}")
    return jsonify({"drafts": state.list_drafts(v, status="pending"),
                    "pending": state.count_drafts(v, "pending")})


@app.route("/api/drafts/<int:draft_id>", methods=["POST"])
def api_draft_update(draft_id):
    from core import state
    data = request.get_json(silent=True) or {}
    status = data.get("status", "dismissed")
    state.set_draft_status(draft_id, status if status in ("sent", "dismissed", "pending") else "dismissed")
    return jsonify({"ok": True})


@app.route("/api/settings", methods=["GET", "POST"])
def api_settings():
    if request.method == "POST":
        patch = request.get_json(silent=True) or {}
        return jsonify(app_settings.save_settings(patch))
    return jsonify(app_settings.get_settings())


@app.route("/health")
def health():
    return jsonify({"status": "ok"})


# ── Scheduler de reindexação do ChromaDB ─────────────────────────────────────
SCHED_CATCHUP_HOURS = 6   # execução perdida (agente fora do ar no horário) roda se voltar em até 6 h


def _due_slot(times: list, now):
    """Horário agendado mais recente que já passou (hoje ou ontem), como datetime."""
    import datetime
    best = None
    for t in times:
        try:
            h, m = map(int, t.split(":"))
        except Exception:
            continue
        for add in (0, -1):
            cand = datetime.datetime.combine(now.date() + datetime.timedelta(days=add), datetime.time(h, m))
            if cand <= now and (best is None or cand > best):
                best = cand
    return best


def _should_fire(slot, now, last_key: str, started) -> bool:
    """Dispara o horário `slot`? No horário (até 2 min de atraso) sempre, se ainda não
    disparou. Atrasado, só se o agente estava fora do ar naquele horário (subiu depois
    dele) e voltou em até SCHED_CATCHUP_HOURS — assim, cadastrar agora um horário que
    já passou hoje não dispara uma execução de surpresa."""
    if slot is None or slot.strftime("%Y-%m-%d %H:%M") == last_key:
        return False
    late = (now - slot).total_seconds()
    if late <= 120:
        return True
    return slot < started and late <= SCHED_CATCHUP_HOURS * 3600


def _indices_scheduler():
    """Roda a manutenção do Obsidian nos horários HH:MM configurados.
    O último disparo é guardado com DATA + hora no banco: antes era só "HH:MM" em
    memória, então cada horário disparava uma única vez por vida do processo (no dia
    seguinte "03:00" == "03:00" e pulava). Se o agente estava fora do ar no horário,
    roda a execução perdida ao voltar, desde que em até SCHED_CATCHUP_HOURS."""
    import time as _t
    import datetime
    from core import state
    started = datetime.datetime.now()
    while True:
        try:
            times = app_settings.get_settings().get("reindex_times", []) or []
            now = datetime.datetime.now()
            slot = _due_slot(times, now)
            if _should_fire(slot, now, state.kv_get("*", "sched_last_slot") or "", started):
                key = slot.strftime("%Y-%m-%d %H:%M")
                late = (now - slot).total_seconds()
                state.kv_set("*", "sched_last_slot", key)   # marca antes: não repete se cair no meio
                extra = f" (atrasada {int(late // 60)} min)" if late > 120 else ""
                log.info(f"[indices-scheduler] manutenção do Obsidian disparada — horário {key}{extra}")
                try:
                    obsidian_maintenance(trigger="agendada")
                except Exception as e:
                    log.error(f"[indices-scheduler] erro: {e}")
        except Exception as e:
            log.warning(f"[indices-scheduler] erro: {e}")
        _t.sleep(20)


def _start_scheduler():
    import time as _t
    t = threading.Thread(target=_indices_scheduler, daemon=True, name="indices-scheduler")
    t.start()
    times = app_settings.get_settings().get("reindex_times", []) or []
    log.info(f"[indices-scheduler] iniciado — horários: {', '.join(times) or 'nenhum'} "
             f"(hora do servidor agora: {_t.strftime('%H:%M %Z')})")


# ── Worker de ingestão assíncrona (destila a fila de emails/mensagens) ───────────
import agent as _agent_mod

WORKER_PAUSE        = int(os.environ.get("AGENT_WORKER_PAUSE", "1800"))  # pausa no limite do LLM
WORKER_MAX_ATTEMPTS = int(os.environ.get("AGENT_WORKER_MAX_ATTEMPTS", "3"))


def _ingest_worker():
    import time as _t
    from core import state
    while True:
        try:
            item = state.queue_peek()
            if not item:
                _t.sleep(3)
                continue
            p = item["payload"]
            src = item.get("source") or "outlook"
            item_date = p.get("date") or p.get("start") or ""
            try:
                r = process_event_payload(**p) if src == "calendar" else process_email_payload(**p)
            except _agent_mod.sdk_llm.LLMRateLimited:
                log.warning(f"[worker] limite de uso do LLM — pausando {WORKER_PAUSE // 60} min (item fica na fila)")
                _t.sleep(WORKER_PAUSE)
                continue
            except Exception as e:
                state.queue_bump(item["id"])
                if item["attempts"] + 1 >= WORKER_MAX_ATTEMPTS:
                    state.mark_processed(src, item["item_id"], item_date=item_date, status="failed")
                    state.queue_delete(item["id"])
                    log.error(f"[worker] desistindo de {item['item_id']} após {WORKER_MAX_ATTEMPTS} tentativas: {e}")
                    _warn_failed_item(src, p, e)
                else:
                    log.warning(f"[worker] erro (tentativa {item['attempts'] + 1}): {e}")
                    _t.sleep(5)
                continue
            path = r.get("path")
            state.mark_processed(src, item["item_id"], item_date=item_date,
                                 note_path=path or "", status="ok" if path else "skip")
            state.queue_delete(item["id"])
            log.info(f"[worker] processado {item['item_id']} — {path or '(sem nota)'}  | fila: {state.queue_len()}")
        except Exception as e:
            log.error(f"[worker] erro no loop: {e}")
            _t.sleep(5)


def _warn_failed_item(src: str, p: dict, err) -> None:
    """Um email que não pôde ser processado NUNCA some em silêncio: vira um to-do de
    aviso (com o link para abrir o email) e um evento na linha do tempo."""
    from core import state
    try:
        v = _agent_mod._vault(p.get("vault") or None)
        subject = p.get("subject") or "(sem assunto)"
        sender = p.get("sender") or p.get("organizer") or ""
        what = "Reunião" if src == "calendar" else "Email"
        title = f"⚠️ {what} não processado — abrir e tratar: {subject}" + (f" ({sender})" if sender else "")
        state.add_todo(v, title[:300], source=src, ref=p.get("msg_id") or p.get("event_id") or "",
                       link=p.get("web_link", ""))
        state.record_event(v, actor="agent", kind="ingest_failed",
                           summary=f"{what} não processado: {subject}"[:200], source=src,
                           detail=str(err)[:1000])
    except Exception as ex:
        log.error(f"[worker] não consegui registrar o aviso do item com falha: {ex}")


def _start_worker():
    t = threading.Thread(target=_ingest_worker, daemon=True, name="ingest-worker")
    t.start()
    log.info("[ingest-worker] iniciado")


def _start_backfill():
    def _run():
        try:
            for v in get_vaults():
                _agent_mod.backfill_emails(v)
        except Exception as e:
            log.warning(f"[emails] backfill: {e}")
    threading.Thread(target=_run, daemon=True, name="emails-backfill").start()


_start_scheduler()
_start_worker()
_start_backfill()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("AGENT_PORT", 8090)), debug=False)
