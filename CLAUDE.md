# Mordomo do Conhecimento — contexto para o Claude

Assistente pessoal sobre um vault Obsidian: destila emails/reuniões do Outlook em notas,
mantém o vault organizado e relacionado, e tem um painel web (chat, to-dos, rascunhos).
**Fale com o usuário em português (pt-BR), de forma direta.**

## Arquitetura

| Peça | Onde | O que faz |
|---|---|---|
| `agent/app.py` | LXC, serviço `obsidian-agent` | Flask: painel web (HTML/JS embutido numa string Python), API, worker de ingestão, agendador da manutenção |
| `agent/agent.py` | idem | Ingestão de email/reunião, to-dos, rascunhos, manutenção do vault, busca, prompts |
| `agent/organizer.py` | idem | Classifica notas pela taxonomia de `00-meta/config/instructions.md` e move |
| `agent/sdk_llm.py` | idem | Claude via Claude Agent SDK (assinatura Pro). Detecta limite de 5h → `LLMRateLimited` |
| `core/` | agent + watcher | `state.py` (SQLite), `indexer.py` (Chroma), `embedder.py`, `vault_fs.py`, `settings.py`, `text.py` |
| `watcher/watcher.py` | LXC, serviço `obsidian-watcher` | Observa o vault (inotify) e indexa no Chroma |
| `scripts/outlook_collector.py` | **PC Windows do usuário** | Lê Caixa de Entrada + Itens Enviados + calendário (win32com) e envia ao agente; atende pedidos de rascunho |
| `scripts/install-outlook-link.bat` | PC do usuário | Registra o protocolo `obsmail:` (abre o email exato no Outlook clássico) |

## Produção (LXC 103, Debian 13, Proxmox)

- Código: `/opt/obsidian` (checkout git). **`deploy/install.sh` faz `git reset` para
  `origin/feature/disk-architecture`** — o que for editado direto em `/opt/obsidian` sem
  commit+push é apagado no próximo deploy.
- Deploy: `sudo bash /opt/obsidian/deploy/install.sh && sudo systemctl restart obsidian-agent obsidian-watcher`
- Env: `/etc/obsidian-agent.env` (segredos: `CLAUDE_CODE_OAUTH_TOKEN`, `AGENT_API_KEY`, …)
- Vault: `VAULT_ROOT=/data/compose/113/vaults` (vault `haleon`) — o ignis (Obsidian) monta o mesmo
- Estado: `DATA_DIR=/data/compose/113/data` → `state.db` (SQLite) e `settings.json`
- ChromaDB 0.5.20 em Docker, `127.0.0.1:8001`. Fuso do servidor: America/Sao_Paulo.
- Memória: LXC com 3 GB. Drop-in `/etc/systemd/system/obsidian-agent.service.d/memory.conf`
  (`MemoryMax=2560M`). **Só o agent carrega o modelo de embeddings**; o watcher pede via
  `POST /internal/embed` (`EMBED_REMOTE_URL=agent` no unit do watcher).
- O painel fica atrás do Cloudflare Access; o collector usa Service Token.

### Diagnóstico rápido
```bash
journalctl -u obsidian-agent --since today --no-pager | tail -50
journalctl -u obsidian-agent --since today --no-pager | grep -E "worker|draft|maintenance|indices-scheduler|ERROR"
journalctl -u obsidian-watcher --since today --no-pager | tail -30
sqlite3 /data/compose/113/data/state.db ".tables"      # ou python3 -c "import sqlite3; ..."
```
Tabelas principais: `processed_items` (dedup do collector), `ingest_queue`, `todos`,
`emails` (metadados, **sem corpo**), `drafts`, `events` (linha do tempo), `kv`.

## Decisões do usuário (respeitar)

- LLM = assinatura Claude Pro via `CLAUDE_CODE_OAUTH_TOKEN`. **Nunca** definir `ANTHROPIC_API_KEY`.
- **DLP: o corpo original do email nunca é gravado** (nem vault nem banco). O vault tem só a
  nota destilada. Rascunho: o collector busca o email completo no Outlook sob demanda e o
  corpo só passa pela memória.
- To-dos **sem prioridade automática** (o usuário define na tela); sempre data de inclusão;
  ordenação por inclusão/prazo/prioridade.
- **Sem rascunho automático**: o tile Email lista os emails e o usuário pede o rascunho.
  Rascunho em texto de email (sem Markdown), cópia em HTML para o Outlook.
- Estrutura do vault: no máximo `knowledge/{categoria}/{arquivo}.md`; categorias fixas vêm
  de `00-meta/config/instructions.md` e nunca são apagadas.
- Nota/rascunho na língua do email original.
- Manutenção do vault incremental (só notas novas desde a última); agendada em Configurações.
- O usuário não gosta de tmux.

## Armadilhas conhecidas

- **O HTML/JS do painel está dentro de uma string Python normal em `app.py`.** Barras
  invertidas precisam ser dobradas: `split('\\n')` no fonte vira `split('\n')` no navegador.
  Um `'\n'` simples quebra TODO o JavaScript da página (já aconteceu). Depois de mexer no
  JS, renderize a página e rode `node --check` no `<script>` extraído.
- `note_id` é o caminho relativo **em minúsculas**; o disco diferencia maiúsculas —
  `vault_fs._resolve` acha o arquivo real ignorando o caso.
- Resposta do LLM com JSON: use `_parse_llm_json` (tolera tabulação/quebra de linha crua).
- Chroma: a coleção guarda `embed_model` nos metadados; trocar `EMBEDDING_MODEL` faz o
  watcher recriar a coleção e reindexar.
- Mermaid é servido localmente (`agent/static/vendor/`); nada de CDN (rede corporativa).

## Como trabalhar

- Branch: `feature/disk-architecture`. Commit + push; depois deploy pelo `install.sh`.
- O collector roda no PC do usuário: mudanças nele exigem que o usuário baixe de novo
  (`curl.exe -L -o outlook_collector.py "https://raw.githubusercontent.com/lucascbd/obsidian/<commit>/scripts/outlook_collector.py"`).
- Teste de verdade antes de dizer que funciona (Chroma real, worker real, navegador com
  Playwright para a UI). Nunca responder com resultado inventado.
