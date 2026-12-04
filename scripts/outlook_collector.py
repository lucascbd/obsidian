#!/usr/bin/env python3
"""
outlook_collector.py — coleta emails novos do Outlook LOCAL e envia ao agente.

Roda no PC do trabalho (Windows, Outlook desktop). O registro do que já foi
processado vive no AGENTE (SQLite), não aqui — o coletor é sem estado:
  1. pergunta ao agente quais emails já foram processados (/api/processed);
  2. lê a Caixa de Entrada na janela de backfill;
  3. envia só os que ainda não estão no banco do agente (/api/ingest-email).

O intervalo de verificação é configurável nas Settings do agente (/api/collector-config).
Se o agente sinalizar limite de uso do LLM (429), pausa e retoma — o próprio banco
do agente garante que nada é reprocessado.

CONFIGURAÇÃO (variáveis de ambiente):
    AGENT_URL        ex.: https://seu-agente.exemplo.com     (obrigatório)
    AGENT_API_KEY    a mesma chave configurada no agente     (obrigatório)
    MAX_PER_RUN      máx. de emails por ciclo (padrão 10)
    RATELIMIT_PAUSE  pausa no limite do LLM, em seg. (padrão 1800)
    BACKFILL_DAYS    varredura inicial em dias; sobrepõe a config do agente se definido
    POLL_SECONDS     intervalo; sobrepõe a config do agente se definido
    CAL_FUTURE_DAYS  janela do calendário à frente (padrão 30; 0 desliga reuniões)
    CAL_PAST_DAYS    janela do calendário para trás (padrão 1)
    CF_ACCESS_CLIENT_ID / CF_ACCESS_CLIENT_SECRET
                     Service Token do Cloudflare Access (se o agente estiver atrás do Access)

USO:
    pip install pywin32 requests truststore
    set AGENT_URL=https://seu-agente...
    set AGENT_API_KEY=xxxxxxxx
    python outlook_collector.py
"""

import os
import sys
import time
import datetime

# TLS da rede corporativa (MITM) → usa o trust store do Windows.
try:
    import truststore
    truststore.inject_into_ssl()
except Exception:
    pass

try:
    import win32com.client
    import pywintypes
    import requests
except ImportError:
    print("Faltam dependências. Rode:  pip install pywin32 requests truststore")
    sys.exit(1)

AGENT_URL       = os.environ.get("AGENT_URL", "").rstrip("/")
AGENT_API_KEY   = os.environ.get("AGENT_API_KEY", "")
MAX_PER_RUN     = int(os.environ.get("MAX_PER_RUN", "100"))  # enfileirar é barato (async no agente)
RATELIMIT_PAUSE = int(os.environ.get("RATELIMIT_PAUSE", "1800"))
_ENV_POLL       = os.environ.get("POLL_SECONDS")       # sobrepõe a config do agente
_ENV_BACKFILL   = os.environ.get("BACKFILL_DAYS")      # sobrepõe a config do agente
# Itens Enviados: por padrão usa a mesma janela do BACKFILL_DAYS; defina para separar.
_ENV_SENT_BACKFILL = os.environ.get("SENT_BACKFILL_DAYS")

OL_INBOX       = 6
OL_SENT        = 5
OL_CALENDAR    = 9
OL_MAIL        = 43
OL_APPOINTMENT = 26
BODY_MAX       = 20000
HEADERS        = {"X-Api-Key": AGENT_API_KEY, "Content-Type": "application/json"}

# Cloudflare Access (Zero Trust): se o agente estiver atrás do Access, crie um
# Service Token e defina estas duas variáveis — o Access deixa o coletor passar.
_CF_ID     = os.environ.get("CF_ACCESS_CLIENT_ID", "")
_CF_SECRET = os.environ.get("CF_ACCESS_CLIENT_SECRET", "")
if _CF_ID and _CF_SECRET:
    HEADERS["CF-Access-Client-Id"] = _CF_ID
    HEADERS["CF-Access-Client-Secret"] = _CF_SECRET

# Janela do calendário (reuniões/calls). 0 em CAL_FUTURE_DAYS desliga o calendário.
CAL_FUTURE_DAYS = int(os.environ.get("CAL_FUTURE_DAYS", "30"))
CAL_PAST_DAYS   = int(os.environ.get("CAL_PAST_DAYS", "1"))


def _folder(fid):
    outlook = win32com.client.Dispatch("Outlook.Application")
    return outlook.GetNamespace("MAPI").GetDefaultFolder(fid)


def _inbox():
    return _folder(OL_INBOX)


_ME_CACHE = {"name": None, "email": None}
PR_SMTP_ADDRESS = "http://schemas.microsoft.com/mapi/proptag/0x39FE001E"


def _smtp_of(address_entry) -> str:
    """Endereço SMTP de um AddressEntry. No Exchange, .Address é um caminho X500
    (/O=EXCHANGELABS/...), então resolve pelo usuário/lista do Exchange."""
    if address_entry is None:
        return ""
    try:
        if (getattr(address_entry, "Type", "") or "").upper() == "EX":
            user = address_entry.GetExchangeUser()
            if user is not None and user.PrimarySmtpAddress:
                return user.PrimarySmtpAddress.lower()
            dl = address_entry.GetExchangeDistributionList()
            if dl is not None and dl.PrimarySmtpAddress:
                return dl.PrimarySmtpAddress.lower()
        return (address_entry.Address or "").lower()
    except Exception:
        return ""


def _me():
    """Nome de exibição do usuário (fallback p/ prioridade quando não há endereços)."""
    if _ME_CACHE["name"] is None:
        try:
            outlook = win32com.client.Dispatch("Outlook.Application")
            _ME_CACHE["name"] = outlook.GetNamespace("MAPI").CurrentUser.Name or ""
        except Exception:
            _ME_CACHE["name"] = ""
    return _ME_CACHE["name"]


def _me_email() -> str:
    """Endereço SMTP do usuário (prioridade exata: estou no Para? no Cc?)."""
    if _ME_CACHE["email"] is None:
        try:
            outlook = win32com.client.Dispatch("Outlook.Application")
            _ME_CACHE["email"] = _smtp_of(outlook.GetNamespace("MAPI").CurrentUser.AddressEntry)
        except Exception:
            _ME_CACHE["email"] = ""
    return _ME_CACHE["email"]


def _sender_email(item) -> str:
    try:
        if (getattr(item, "SenderEmailType", "") or "").upper() == "EX":
            return _smtp_of(item.Sender)
        return (getattr(item, "SenderEmailAddress", "") or "").lower()
    except Exception:
        return ""


def _recipient_emails(item) -> tuple:
    """(para, cc) como listas de endereços SMTP. Type: 1=Para, 2=Cc, 3=Cco."""
    to, cc = [], []
    try:
        for r in item.Recipients:
            addr = ""
            try:
                addr = (r.PropertyAccessor.GetProperty(PR_SMTP_ADDRESS) or "").lower()
            except Exception:
                pass
            if not addr:
                addr = _smtp_of(getattr(r, "AddressEntry", None))
            if not addr:
                continue
            (to if r.Type == 1 else cc if r.Type == 2 else []).append(addr)
    except Exception:
        pass
    return to, cc


def _config() -> dict:
    """Lê intervalo/backfill/filtro do agente; env tem prioridade quando definido."""
    poll, backfill, skip = 300, 0, []
    try:
        r = requests.get(f"{AGENT_URL}/api/collector-config", headers=HEADERS, timeout=30, allow_redirects=False)
        if r.status_code == 200:
            d = r.json()
            poll, backfill = int(d.get("poll_seconds", 300)), int(d.get("backfill_days", 0))
            skip = [str(p).lower() for p in d.get("skip_patterns", [])]
    except Exception:
        pass
    if _ENV_POLL:
        poll = int(_ENV_POLL)
    if _ENV_BACKFILL:
        backfill = int(_ENV_BACKFILL)
    sent_backfill = int(_ENV_SENT_BACKFILL) if _ENV_SENT_BACKFILL else backfill
    return {"poll": max(30, poll), "backfill": max(0, backfill), "skip": skip,
            "sent_backfill": max(0, sent_backfill),
            "cal_future": CAL_FUTURE_DAYS, "cal_past": CAL_PAST_DAYS}


def _skip(sender: str, subject: str, patterns: list) -> bool:
    if not patterns:
        return False
    hay = f"{sender} {subject}".lower()
    return any(p in hay for p in patterns)


def _processed_ids(since_date: str, source: str = "outlook"):
    """Retorna (set_de_ids, ok). ok=False sinaliza falha na leitura → NÃO reenviar
    tudo às cegas (o chamador pausa, para não ficar em loop sobre os mesmos itens)."""
    try:
        r = requests.get(f"{AGENT_URL}/api/processed",
                         params={"source": source, "since": since_date},
                         headers=HEADERS, timeout=60, allow_redirects=False)
        if r.status_code == 200:
            return set(r.json().get("ids", [])), True
        print(f"  ⚠ /api/processed respondeu {r.status_code}: {r.text[:150]}")
        print("     (sem a lista de processados o dedup não funciona — verifique a AGENT_API_KEY do servidor)")
    except Exception as e:
        print("  ⚠ não consegui ler /api/processed:", e)
    return set(), False


def _post(endpoint: str, payload: dict) -> str:
    r = requests.post(f"{AGENT_URL}{endpoint}", json=payload, headers=HEADERS, timeout=60, allow_redirects=False)
    if 200 <= r.status_code < 300:
        return "ok"
    print(f"  ❌ agente respondeu {r.status_code}: {r.text[:150]}")
    return "error"


def _send(payload: dict) -> str:
    """'ok' | 'error'. O agente só ENFILEIRA (202) — a destilação é assíncrona no servidor."""
    r = requests.post(f"{AGENT_URL}/api/ingest-email", json=payload, headers=HEADERS, timeout=60, allow_redirects=False)
    if 200 <= r.status_code < 300:
        return "ok"
    print(f"  ❌ agente respondeu {r.status_code}: {r.text[:150]}")
    return "error"


# ── Rascunho sob demanda: o painel pede, o collector busca o email no Outlook ──
REQUEST_POLL = int(os.environ.get("REQUEST_POLL", "10"))
PR_INTERNET_MESSAGE_ID = "http://schemas.microsoft.com/mapi/proptag/0x1035001F"
FULL_EMAIL_MAX = 60000


def _find_mail(entry_id: str, msg_id: str):
    """Acha o email pelo EntryID; se ele mudou de pasta, procura pelo Message-ID na
    Caixa de Entrada e nos Itens Enviados."""
    outlook = win32com.client.Dispatch("Outlook.Application")
    ns = outlook.GetNamespace("MAPI")
    if entry_id:
        try:
            return ns.GetItemFromID(entry_id)
        except Exception:
            pass
    if msg_id and "'" not in msg_id:
        for fid in (OL_INBOX, 5):   # 5 = Itens Enviados
            try:
                items = ns.GetDefaultFolder(fid).Items.Restrict(
                    f'@SQL="{PR_INTERNET_MESSAGE_ID}" = \'{msg_id}\'')
                if items.Count:
                    return items.Item(1)
            except Exception:
                pass
    return None


def _full_email_text(item) -> str:
    """Cabeçalho + corpo completo (inclui o histórico da conversa citado no corpo)."""
    try:
        rt = item.ReceivedTime
        when = f"{rt.year}-{rt.month:02d}-{rt.day:02d} {rt.hour:02d}:{rt.minute:02d}"
    except Exception:
        when = ""
    head = (f"De: {getattr(item, 'SenderName', '')} <{_sender_email(item)}>\n"
            f"Para: {getattr(item, 'To', '')}\n"
            f"Cc: {getattr(item, 'CC', '')}\n"
            f"Data: {when}\n"
            f"Assunto: {getattr(item, 'Subject', '')}\n\n")
    return (head + (getattr(item, "Body", "") or ""))[:FULL_EMAIL_MAX]


def _serve_draft_requests() -> None:
    try:
        r = requests.get(f"{AGENT_URL}/api/email-requests", headers=HEADERS, timeout=15,
                         allow_redirects=False)
        if r.status_code != 200:
            return
        reqs = r.json().get("requests", [])
    except Exception:
        return
    for q in reqs:
        print(f"  ✍️ pedido de rascunho: {q.get('subject', '')[:60]}")
        payload = {"vault": q.get("vault"), "msg_id": q.get("msg_id")}
        try:
            item = _find_mail(q.get("entry_id", ""), q.get("msg_id", ""))
            if item is None:
                payload.update(found=False, error="o email não foi encontrado no Outlook (movido ou apagado?)")
            else:
                payload.update(found=True, full_email=_full_email_text(item))
        except Exception as e:
            payload.update(found=False, error=f"erro ao abrir o email no Outlook: {e}"[:300])
        try:
            requests.post(f"{AGENT_URL}/api/email-body", json=payload, headers=HEADERS, timeout=60,
                          allow_redirects=False)
            print("    ✅ email enviado ao agente" if payload.get("found") else f"    ⚠ {payload.get('error')}")
        except Exception as e:
            print("    ❌ falha de rede ao enviar o email:", e)


def _cycle(cfg: dict) -> str:
    """Caixa de Entrada + Itens Enviados (suas respostas também viram conhecimento)."""
    r_in = _cycle_folder(cfg, OL_INBOX, "in", cfg["backfill"])
    r_out = _cycle_folder(cfg, OL_SENT, "out", cfg.get("sent_backfill", cfg["backfill"]))
    if "ok" in (r_in, r_out):
        return "ok"
    return r_in


def _cycle_folder(cfg: dict, folder_id: int, direction: str, backfill_days: int) -> str:
    label = "Caixa de Entrada" if direction == "in" else "Itens Enviados"
    time_prop = "ReceivedTime" if direction == "in" else "SentOn"
    window = datetime.datetime.now() - datetime.timedelta(days=backfill_days)
    done, ok = _processed_ids(window.strftime("%Y-%m-%d"))
    if not ok:
        # Sem a lista de processados, reenviar tudo = loop sobre os mesmos emails.
        print(f"  ⏸ [{label}] pulo este ciclo até conseguir ler os processados do agente.")
        return "idle"
    patterns = cfg.get("skip", [])
    skipped = 0

    try:
        items = _folder(folder_id).Items
    except pywintypes.com_error as e:
        print(f"  ❌ [{label}] Outlook indisponível:", e)
        return "idle"

    try:
        items.Sort(f"[{time_prop}]", True)  # novos primeiro
    except Exception:
        pass

    novos = []
    for item in items:
        if getattr(item, "Class", None) != OL_MAIL:
            continue
        try:
            rt = getattr(item, time_prop)
            received = datetime.datetime(rt.year, rt.month, rt.day, rt.hour, rt.minute, rt.second)
        except Exception:
            continue
        if received < window:
            break
        mid = getattr(item, "InternetMessageID", "") or getattr(item, "EntryID", "")
        if not mid or mid in done:
            continue
        sender = getattr(item, "SenderName", "") or getattr(item, "SenderEmailAddress", "") or ""
        subject = getattr(item, "Subject", "") or ""
        if _skip(sender, subject, patterns):
            skipped += 1
            continue
        novos.append((item, mid, received))

    novos.reverse()  # mais antigo primeiro
    if not novos:
        print(f"  [{label}] nenhum email novo." + (f" ({skipped} ignorado(s) pelo filtro)" if skipped else ""))
        return "idle"
    if skipped:
        print(f"  [{label}] ({skipped} ignorado(s) pelo filtro)")

    print(f"  [{label}] {len(novos)} email(s) na fila (processando até {MAX_PER_RUN}).")
    for item, mid, received in novos[:MAX_PER_RUN]:
        subject = getattr(item, "Subject", "") or "(sem assunto)"
        sender = getattr(item, "SenderName", "") or getattr(item, "SenderEmailAddress", "") or "?"
        body = (getattr(item, "Body", "") or "")[:BODY_MAX]
        to_emails, cc_emails = _recipient_emails(item)
        # Abre o email no Outlook clássico via protocolo próprio obsmail:<EntryID>.
        # Registre o protocolo no PC uma vez com scripts/install-outlook-link.bat
        # (usa a API COM do Outlook: GetItemFromID → abre o email exato).
        entry_id = getattr(item, "EntryID", "") or ""
        web_link = ("obsmail:" + entry_id) if entry_id else ""
        payload = {"subject": subject, "from": sender,
                   "date": received.strftime("%Y-%m-%d %H:%M"), "body": body, "msg_id": mid,
                   "to": (getattr(item, "To", "") or "")[:500],
                   "cc": (getattr(item, "CC", "") or "")[:500],
                   "me": _me(),
                   # Endereços SMTP: papel do usuário (Para/Cc) e lista de comunicados.
                   "from_email": _sender_email(item),
                   "to_emails": ";".join(to_emails),
                   "cc_emails": ";".join(cc_emails),
                   "me_email": _me_email(),
                   "direction": direction,      # in = recebido · out = enviado por você
                   "web_link": web_link}
        who = sender if direction == "in" else "para " + ((getattr(item, "To", "") or "?")[:40])
        print(f"  → {received:%Y-%m-%d %H:%M} [{who}] {subject[:55]}")
        try:
            r = _send(payload)
        except Exception as e:
            print("    ❌ falha de rede (retoma no próximo ciclo):", e)
            continue  # idempotente no agente; reenvio é seguro
        print("    ✅ enfileirado" if r == "ok" else "    ⚠ não enfileirado (tenta de novo depois)")

    if len(novos) > MAX_PER_RUN:
        print(f"  [{label}] … ainda {len(novos) - MAX_PER_RUN} p/ enfileirar; continua no próximo ciclo.")
    return "ok"


def _cycle_calendar(cfg: dict):
    """Lê reuniões/compromissos do Calendário na janela [agora-past, agora+future]
    e envia os novos ao agente (/api/ingest-event)."""
    fut, past = cfg.get("cal_future", 0), cfg.get("cal_past", 1)
    if fut <= 0:
        return
    now = datetime.datetime.now()
    ws, we = now - datetime.timedelta(days=past), now + datetime.timedelta(days=fut)
    done, ok = _processed_ids(ws.strftime("%Y-%m-%d"), source="calendar")
    if not ok:
        print("  ⏸ pulo o calendário até conseguir ler os processados do agente.")
        return

    try:
        items = _folder(OL_CALENDAR).Items
        items.IncludeRecurrences = True           # expande séries recorrentes
        items.Sort("[Start]")
        restrict = "[Start] >= '%s' AND [Start] <= '%s'" % (
            ws.strftime("%m/%d/%Y %I:%M %p"), we.strftime("%m/%d/%Y %I:%M %p"))
        seq = items.Restrict(restrict)
    except Exception as e:
        print("  ⚠ calendário indisponível:", e)
        return

    novos, count = [], 0
    for appt in seq:
        count += 1
        if count > 2000:
            break
        if getattr(appt, "Class", None) != OL_APPOINTMENT:
            continue
        try:
            st = appt.Start
            start = datetime.datetime(st.year, st.month, st.day, st.hour, st.minute)
        except Exception:
            continue
        if start < ws or start > we:
            continue
        gaid = getattr(appt, "GlobalAppointmentID", "") or getattr(appt, "EntryID", "")
        eid = f"{gaid}|{start:%Y-%m-%d %H:%M}"
        if not gaid or eid in done:
            continue
        novos.append((appt, eid, start))

    if not novos:
        print("  nenhuma reunião nova.")
        return
    print(f"  {len(novos)} reunião(ões) nova(s) (enviando até {MAX_PER_RUN}).")
    for appt, eid, start in novos[:MAX_PER_RUN]:
        try:
            en = appt.End
            end = datetime.datetime(en.year, en.month, en.day, en.hour, en.minute).strftime("%Y-%m-%d %H:%M")
        except Exception:
            end = ""
        payload = {
            "subject":   getattr(appt, "Subject", "") or "(sem título)",
            "start":     start.strftime("%Y-%m-%d %H:%M"),
            "end":       end,
            "organizer": getattr(appt, "Organizer", "") or "",
            "location":  getattr(appt, "Location", "") or "",
            "attendees": (getattr(appt, "RequiredAttendees", "") or "")[:500],
            "body":      (getattr(appt, "Body", "") or "")[:BODY_MAX],
            "event_id":  eid,
        }
        print(f"  → {start:%Y-%m-%d %H:%M} {payload['subject'][:55]}")
        try:
            r = _post("/api/ingest-event", payload)
        except Exception as e:
            print("    ❌ falha de rede (retoma depois):", e)
            continue
        print("    ✅ enfileirado" if r == "ok" else "    ⚠ não enfileirado")


def main():
    if not AGENT_URL or not AGENT_API_KEY:
        print("Configure AGENT_URL e AGENT_API_KEY. Ex.:")
        print("  set AGENT_URL=https://seu-agente...")
        print("  set AGENT_API_KEY=xxxxxxxx")
        sys.exit(1)

    print(f"Coletor de email iniciado. Agente: {AGENT_URL}")
    try:
        h = requests.get(f"{AGENT_URL}/health", timeout=15, allow_redirects=False)
        print(f"Conexão com o agente: {'OK' if h.status_code == 200 else 'resposta ' + str(h.status_code)}")
    except Exception as e:
        print(f"⚠ Não consegui falar com o agente ({AGENT_URL}): {e}")

    cfg = _config()
    if cfg["backfill"] > 0 or cfg.get("sent_backfill"):
        print(f"Varredura: Caixa de Entrada últimos {cfg['backfill']} dias · Itens Enviados últimos "
              f"{cfg.get('sent_backfill', cfg['backfill'])} dias (resumível via banco do agente).")
    if cfg["cal_future"] > 0:
        print(f"Calendário: reuniões de {cfg['cal_past']} dia(s) atrás até {cfg['cal_future']} dias à frente.")
    print("Ctrl+C para parar — retoma no mesmo ponto (o banco do agente é a fonte da verdade).\n")

    while True:
        result = "ok"
        try:
            cfg = _config()   # relê o intervalo a cada ciclo (editável nas Settings)
            print(f"[{datetime.datetime.now():%H:%M:%S}] verificando emails… (intervalo {cfg['poll']}s)")
            result = _cycle(cfg)
            print(f"[{datetime.datetime.now():%H:%M:%S}] verificando calendário…")
            _cycle_calendar(cfg)
        except Exception as e:
            print("  ⚠ erro no ciclo:", e)
        # Espera o próximo ciclo atendendo, a cada REQUEST_POLL s, os pedidos de
        # rascunho feitos no painel (o agente não consegue chamar este PC).
        wait_until = time.time() + (RATELIMIT_PAUSE if result == "ratelimit" else cfg["poll"])
        while time.time() < wait_until:
            _serve_draft_requests()
            time.sleep(max(1, min(REQUEST_POLL, wait_until - time.time())))


if __name__ == "__main__":
    main()
