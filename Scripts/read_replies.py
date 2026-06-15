"""
Reply Agent — reads info@christiangrosselfinger.com inbox, classifies venue
replies, auto-replies where appropriate, updates CSVs, sends daily summary.
"""

from __future__ import annotations

import base64
import csv
import json
import os
import re
import subprocess
import time
from datetime import datetime
from email.mime.text import MIMEText
from pathlib import Path

import io

VOICE_FLAG = Path.home() / ".voice_mode"

def speak(text: str):
    if VOICE_FLAG.exists():
        subprocess.run(["say", text])

import requests
import anthropic
from dotenv import load_dotenv
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

# ── Paths ─────────────────────────────────────────────────────────────────────

ROOT       = Path(__file__).parent.parent
AGENT_ROOT = ROOT.parent / "My first Agent"

load_dotenv(AGENT_ROOT / ".env")

TOKEN_FILE     = AGENT_ROOT / "token.json"
ARTIST_PROFILE = (AGENT_ROOT / "resources" / "artist_profile.md").read_text()
EMAIL_LOG      = AGENT_ROOT / "output" / "email_log.csv"
VENUES_CSV     = AGENT_ROOT / "output" / "venues_organised.csv"
LEG_DIR        = AGENT_ROOT / "output" / "tour_2027"
PROCESSED_FILE      = ROOT / "output" / "processed_replies.json"
CAMPAIGN_CACHE_FILE = ROOT / "output" / "campaign_index_cache.json"

SUMMARY_TO   = "chriskomposer@gmail.com"
SENDER_EMAIL = "info@christiangrosselfinger.com"
LABEL_NAME   = "Reply Agent"

SCOPES = [
    "https://mail.google.com/",
]

TEST_EMAILS = {"chriskomposer@hotmail.com", "chriskomposer@gmail.com"}

# ── Auth ──────────────────────────────────────────────────────────────────────

def get_credentials() -> Credentials:
    creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
    if not creds.valid and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        TOKEN_FILE.write_text(creds.to_json())
    return creds

# ── Gmail helpers ─────────────────────────────────────────────────────────────

def get_header(msg: dict, name: str) -> str:
    for h in msg["payload"].get("headers", []):
        if h["name"].lower() == name.lower():
            return h["value"]
    return ""

def get_body(msg: dict) -> str:
    def _decode(data):
        return base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")

    def _strip_html(html):
        html = re.sub(r"<br\s*/?>", "\n", html, flags=re.IGNORECASE)
        html = re.sub(r"<li[^>]*>", "\n• ", html, flags=re.IGNORECASE)
        return re.sub(r"[ \t]+", " ", re.sub(r"<[^>]+>", " ", html)).strip()

    def _walk(payload):
        mime = payload.get("mimeType", "")
        data = payload.get("body", {}).get("data", "")
        if data:
            if mime == "text/plain":
                return ("plain", _decode(data))
            if mime == "text/html":
                return ("html", _strip_html(_decode(data)))
        plain = html = None
        for part in payload.get("parts", []):
            r = _walk(part)
            if r and r[0] == "plain" and not plain:
                plain = r[1]
            elif r and r[0] == "html" and not html:
                html = r[1]
        if plain:
            return ("plain", plain)
        if html:
            return ("html", html)
        return None

    r = _walk(msg.get("payload", {}))
    return r[1] if r else ""

def get_attachments(service, msg_id: str, msg: dict) -> list[dict]:
    """
    Returns a list of {filename, mime_type, text} for each readable attachment.
    Supports PDF and plain-text files. Silently skips images and other binaries.
    """
    results = []

    def _walk(payload, parent_msg_id):
        mime = payload.get("mimeType", "")
        filename = payload.get("filename", "")
        body_data = payload.get("body", {})
        attach_id = body_data.get("attachmentId")

        if attach_id and filename:
            try:
                att = service.users().messages().attachments().get(
                    userId="me", messageId=parent_msg_id, id=attach_id
                ).execute()
                raw = base64.urlsafe_b64decode(att["data"])

                text = None
                if mime == "text/plain":
                    text = raw.decode("utf-8", errors="replace")
                elif mime == "application/pdf" or filename.lower().endswith(".pdf"):
                    try:
                        from pypdf import PdfReader
                        reader = PdfReader(io.BytesIO(raw))
                        pages = [p.extract_text() or "" for p in reader.pages]
                        text = "\n".join(pages).strip()
                    except Exception as e:
                        text = f"[PDF read error: {e}]"

                if text is not None:
                    results.append({"filename": filename, "mime_type": mime, "text": text})
            except Exception as e:
                results.append({"filename": filename, "mime_type": mime, "text": f"[Attachment read error: {e}]"})

        for part in payload.get("parts", []):
            _walk(part, parent_msg_id)

    _walk(msg.get("payload", {}), msg_id)
    return results

def get_thread_history(service, thread_id: str, current_msg_id: str) -> str:
    """Return previous messages in the thread as a readable context string."""
    try:
        thread = service.users().threads().get(userId="me", id=thread_id, format="full").execute()
    except Exception:
        return ""
    lines = []
    for msg in thread.get("messages", []):
        if msg["id"] == current_msg_id:
            break
        hdrs = {h["name"].lower(): h["value"] for h in msg["payload"].get("headers", [])}
        sender = "Christian" if "christiangrosselfinger.com" in hdrs.get("from", "") else "Venue"
        body = get_body(msg)
        if body and body.strip():
            lines.append(f"[{sender}]: {body.strip()[:600]}")
    return "\n\n".join(lines)

def send_email(service, to, subject, body, thread_id=None, in_reply_to=None, references=None):
    msg = MIMEText(body, "plain", "utf-8")
    msg["To"] = to
    msg["From"] = SENDER_EMAIL
    msg["Subject"] = subject
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
    if references:
        msg["References"] = references
    payload = {"raw": base64.urlsafe_b64encode(msg.as_bytes()).decode()}
    if thread_id:
        payload["threadId"] = thread_id
    service.users().messages().send(userId="me", body=payload).execute()

def get_or_create_label(service) -> str:
    for label in service.users().labels().list(userId="me").execute().get("labels", []):
        if label["name"] == LABEL_NAME:
            return label["id"]
    created = service.users().labels().create(
        userId="me",
        body={"name": LABEL_NAME, "labelListVisibility": "labelShow", "messageListVisibility": "show"},
    ).execute()
    print(f"  Created Gmail label: {LABEL_NAME}")
    return created["id"]

def archive(service, msg_id, label_id):
    service.users().messages().modify(
        userId="me", id=msg_id,
        body={"addLabelIds": [label_id], "removeLabelIds": ["INBOX", "UNREAD"]},
    ).execute()

# ── Campaign index ────────────────────────────────────────────────────────────

def load_campaign_emails() -> dict[str, str]:
    result = {}
    with open(EMAIL_LOG, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            email = row["Email"].strip().lower()
            if email not in TEST_EMAILS:
                result[email] = row["Venue"].strip()
    return result

def _norm_subject(s: str) -> str:
    s = s.strip()
    prev = None
    while s != prev:
        prev = s
        s = re.sub(r"^(Re|R|AW|SV|Rif|Fwd?)[:\s]+", "", s, flags=re.IGNORECASE).strip()
        s = re.sub(r"^\([^)]{0,60}\)\s*", "", s).strip()
        s = re.sub(
            r"^(Automatische Antwort|Automatic Reply|Auto-Reply|Auto:|Abwesenheitsnotiz|"
            r"Out of Office|Réponse automatique|Risposta automatica|Resposta automática)[:\s]*",
            "", s, flags=re.IGNORECASE
        ).strip()
    return s.lower()

def load_campaign_index_cache():
    """Load cached campaign index. Returns (thread_map, subject_map, domain_map, last_updated) or None."""
    if not CAMPAIGN_CACHE_FILE.exists():
        return None
    try:
        data = json.loads(CAMPAIGN_CACHE_FILE.read_text())
        thread_map  = {k: tuple(v) for k, v in data["thread_map"].items()}
        subject_map = {k: tuple(v) for k, v in data["subject_map"].items()}
        domain_map  = {k: tuple(v) for k, v in data["domain_map"].items()}
        return thread_map, subject_map, domain_map, data["last_updated"]
    except Exception:
        return None

def save_campaign_index_cache(thread_map: dict, subject_map: dict, domain_map: dict):
    """Save campaign index to local cache with current timestamp."""
    data = {
        "last_updated": datetime.now().isoformat(),
        "thread_map":   {k: list(v) for k, v in thread_map.items()},
        "subject_map":  {k: list(v) for k, v in subject_map.items()},
        "domain_map":   {k: list(v) for k, v in domain_map.items()},
    }
    CAMPAIGN_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    CAMPAIGN_CACHE_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False))

def build_campaign_index(service, since_dt: str | None = None) -> tuple[dict, dict, dict]:
    """
    Returns:
      thread_map  {threadId → (venue_name, original_recipient)}
      subject_map {normalised_subject → (venue_name, original_recipient)}
      domain_map  {sender_domain → (venue_name, original_recipient)}
    If since_dt (ISO datetime string) is given, only scans sent emails after that date.
    """
    campaign = load_campaign_emails()
    thread_map, subject_map, domain_map = {}, {}, {}
    query = ""
    if since_dt:
        dt = datetime.fromisoformat(since_dt)
        query = f"after:{dt.strftime('%Y/%m/%d')}"
    page_token = None
    while True:
        kwargs = {"userId": "me", "labelIds": ["SENT"], "maxResults": 500}
        if page_token:
            kwargs["pageToken"] = page_token
        if query:
            kwargs["q"] = query
        result = service.users().messages().list(**kwargs).execute()
        for ref in result.get("messages", []):
            msg = service.users().messages().get(
                userId="me", id=ref["id"], format="metadata",
                metadataHeaders=["To", "Subject"]
            ).execute()
            hdrs = {h["name"].lower(): h["value"] for h in msg["payload"].get("headers", [])}
            m = re.search(r"[\w.+-]+@[\w.-]+\.[a-z]{2,}", hdrs.get("to", ""), re.IGNORECASE)
            if m:
                addr = m.group(0).lower()
                if addr in campaign:
                    entry = (campaign[addr], addr)
                    thread_map[msg["threadId"]] = entry
                    norm = _norm_subject(hdrs.get("subject", ""))
                    if norm:
                        subject_map[norm] = entry
                    domain = addr.split("@")[-1]
                    if domain and domain not in ("gmail.com", "yahoo.com", "hotmail.com", "outlook.com"):
                        domain_map[domain] = entry
        page_token = result.get("nextPageToken")
        if not page_token:
            break
    return thread_map, subject_map, domain_map

def match_message(msg_ref, thread_map, subject_map, domain_map, subject, from_header) -> tuple | None:
    """Try to match an inbox message to a campaign venue. Returns (venue_name, original_recipient) or None."""
    # 1. Thread match
    if msg_ref.get("threadId") in thread_map:
        return thread_map[msg_ref["threadId"]]
    # 2. Subject match (catches venues that sent a fresh email or auto-reply)
    norm = _norm_subject(subject)
    if norm and norm in subject_map:
        return subject_map[norm]
    # 3. Sender domain match (catches auto-replies from a different address at the same domain)
    m = re.search(r"@([\w.-]+\.[a-z]{2,})", from_header, re.IGNORECASE)
    if m:
        domain = m.group(1).lower()
        if domain in domain_map:
            return domain_map[domain]
    return None

IDENTIFY_VENUE_PROMPT = """An email arrived at info@christiangrosselfinger.com from {sender} with subject "{subject}".
Christian Grosselfinger is a musician who recently sent booking emails to the venues below.

Email body:
{body}

Venue list (name | original email):
{venue_list}

Does this email appear to be a reply from one of these venues? Look for: venue name mentioned, address, context clues, domain match.
Return JSON only: {{"venue_name": "...", "original_email": "...", "confidence": "high/medium/low"}} or {{"venue_name": null}} if you cannot identify it."""

def identify_venue_from_body(client, body: str, subject: str, from_hdr: str, campaign: dict) -> tuple | None:
    """Ask Claude to identify which campaign venue sent an unmatched email. Returns (venue_name, original_email) or None."""
    venue_list = "\n".join(f"{name} | {email}" for email, name in list(campaign.items())[:150])
    prompt = IDENTIFY_VENUE_PROMPT.format(
        sender=from_hdr, subject=subject, body=body[:1500], venue_list=venue_list
    )
    try:
        resp = client.messages.create(
            model="claude-haiku-4-5-20251001", max_tokens=150,
            messages=[{"role": "user", "content": prompt}],
        )
        raw = re.sub(r"^```[a-z]*\n?|\n?```$", "", resp.content[0].text.strip())
        data = json.loads(raw)
        if data.get("venue_name") and data.get("confidence") in ("high", "medium"):
            # Find the original email for this venue name
            for email, name in campaign.items():
                if name.lower() == data["venue_name"].lower():
                    return (name, email)
            # Fallback: use what Claude returned if it looks like an email
            orig = data.get("original_email", "")
            if orig and orig in campaign:
                return (campaign[orig], orig)
    except Exception:
        pass
    return None

# ── Processed IDs ─────────────────────────────────────────────────────────────

def load_processed() -> set[str]:
    if PROCESSED_FILE.exists():
        return set(json.loads(PROCESSED_FILE.read_text()))
    return set()

def save_processed(ids: set[str]):
    PROCESSED_FILE.parent.mkdir(parents=True, exist_ok=True)
    PROCESSED_FILE.write_text(json.dumps(sorted(ids), indent=2))

# ── Classification ────────────────────────────────────────────────────────────

CLASSIFY_PROMPT = """Classify this reply to a venue booking email from musician Christian Grosselfinger.
{thread_context}
<reply>{reply}</reply>

Categories:
- REJECTION      — hard decline: explicitly says not interested, permanently no availability, or is closing/not taking bookings at all. Do NOT use for wrong genre — use WRONG_SHOW instead.
- CAPACITY_FULL  — venue is currently fully booked or has no capacity right now, but does NOT say never. Examples: "wir haben keine Kapazitäten", "we have no free dates", "siamo al completo". Do NOT use REJECTION for these — they may be reachable next year.
- WRONG_SHOW     — venue says the specific show proposed doesn't fit their concept/audience/style/programme, but does NOT outright reject Christian as a performer. Examples: "passt nicht in unser Konzept", "not our genre", "our audience prefers classical/jazz/etc", "too loud/heavy for us", "doesn't match our programming", "not what our audience expects", "ne correspond pas à notre programmation", "non si adatta al nostro pubblico". Note: also classify as WRONG_SHOW if venue suggests another venue instead.
- STANDBY        — soft non-reply: automated message saying they'll only respond if interested, or "we'll get back to you if it works out"
- BASIC_QUESTION — asks about show duration, instruments, tech rider, what the show is
- BOOKING        — interest in booking, asks about dates
- FEE            — asks about Christian's fee or payment to him
- VENUE_COST     — venue asks Christian to pay them a donation, rent, or upfront fee
- NEGOTIATION    — proposes dates, contract terms, asks for more details
- EMAIL_CHANGED  — old address discontinued, provides new one
- AMBIGUOUS      — unclear intent
- DO_NOT_CONTACT — venue explicitly asks to be removed from the list, to stop receiving emails, or expresses clear frustration at being contacted repeatedly. Examples: "please remove us from your list", "bitte nehmen Sie uns vom Verteiler", "ne me contactez plus", "non contattarmi più", "ich habe bereits mehrfach geantwortet". This overrides REJECTION — if they ask to be removed, use DO_NOT_CONTACT even if they also decline.

For VENUE_COST also extract venue_fee_amount (numeric value in euros/pounds, or null if not specified).
For EMAIL_CHANGED also extract new_email (best address for booking) and new_contact (person name or null).

JSON only: {{"category":"...","language":"en/de/it/fr/es/pt/other","summary":"one sentence","new_email":null,"new_contact":null,"venue_fee_amount":null}}"""

def classify(client, text: str, thread_history: str = "") -> dict:
    ctx = f"<previous_conversation>\n{thread_history}\n</previous_conversation>\n\n" if thread_history else ""
    for attempt in range(3):
        resp = client.messages.create(
            model="claude-haiku-4-5-20251001", max_tokens=200,
            messages=[{"role": "user", "content": CLASSIFY_PROMPT.format(reply=text[:1500], thread_context=ctx)}],
        )
        raw = re.sub(r"^```[a-z]*\n?|\n?```$", "", resp.content[0].text.strip())
        if not raw:
            print(f"    ⚠ classify: empty response (attempt {attempt+1}/3), retrying…")
            continue
        try:
            return json.loads(raw)
        except json.JSONDecodeError as e:
            print(f"    ⚠ classify: JSON parse error (attempt {attempt+1}/3): {e}\n    raw={raw!r}")
    return {"category": "AMBIGUOUS", "language": "en", "summary": "Could not classify — manual review needed", "new_email": None, "new_contact": None, "venue_fee_amount": None}

# ── Reply templates ───────────────────────────────────────────────────────────

REJECTION_TMPL = {
    "en": "Thank you for getting back to me — no worries at all. I'll keep {venue} in mind for future tours. Wishing you a great season ahead!\n\nBest regards,\nChristian Grosselfinger\nwww.christiangrosselfinger.com\ninfo@christiangrosselfinger.com\n+39 324 6097709",
    "de": "Vielen Dank für Ihre Rückmeldung — kein Problem. Ich werde {venue} für zukünftige Tourneen im Gedächtnis behalten. Ich wünsche Ihnen eine tolle Saison!\n\nMit freundlichen Grüßen,\nChristian Grosselfinger\nwww.christiangrosselfinger.com\ninfo@christiangrosselfinger.com\n+39 324 6097709",
    "it": "Grazie per la risposta — nessun problema. Terrò presente {venue} per i prossimi tour. Le auguro una buona stagione!\n\nCordiali saluti,\nChristian Grosselfinger\nwww.christiangrosselfinger.com\ninfo@christiangrosselfinger.com\n+39 324 6097709",
    "fr": "Merci pour votre retour — pas de souci. Je garderai {venue} à l'esprit pour les prochaines tournées. Je vous souhaite une excellente saison !\n\nCordialement,\nChristian Grosselfinger\nwww.christiangrosselfinger.com\ninfo@christiangrosselfinger.com\n+39 324 6097709",
}

CAPACITY_FULL_TMPL = {
    "en": "Thank you for your reply. May I ask — are you fully booked for the foreseeable future, or is there a period when capacity might open up? I'm asking because I'll be touring again in 2027 and would love to explore whether we could make something work then.\n\nIf you'd prefer not to be contacted again, just let me know and I'll remove you from my list.\n\nBest regards,\nChristian Grosselfinger\nwww.christiangrosselfinger.com\ninfo@christiangrosselfinger.com\n+39 324 6097709",
    "de": "Vielen Dank für Ihre Rückmeldung. Darf ich kurz nachfragen: Sind Sie bis auf Weiteres ausgebucht, oder gibt es einen bestimmten Zeitraum, ab dem wieder Kapazitäten frei wären? Ich frage, weil ich 2027 erneut auf Europatournee sein werde und gerne prüfen würde, ob sich dann eine Zusammenarbeit ergibt.\n\nFalls Sie es vorziehen, nicht kontaktiert zu werden, teilen Sie mir das gerne mit – ich nehme Sie dann aus meiner Liste und melde mich nicht mehr.\n\nMit freundlichen Grüßen,\nChristian Grosselfinger\nwww.christiangrosselfinger.com\ninfo@christiangrosselfinger.com\n+39 324 6097709",
    "it": "Grazie per la risposta. Posso chiedere — siete al completo per il futuro prevedibile, o c'è un periodo in cui potrebbe esserci disponibilità? Chiedo perché sarò di nuovo in tour nel 2027 e mi piacerebbe verificare se potremmo organizzare qualcosa allora.\n\nSe preferisce non essere ricontattato, me lo faccia sapere e la rimuoverò dalla mia lista.\n\nCordiali saluti,\nChristian Grosselfinger\nwww.christiangrosselfinger.com\ninfo@christiangrosselfinger.com\n+39 324 6097709",
    "fr": "Merci pour votre réponse. Puis-je vous demander — êtes-vous complet pour l'avenir prévisible, ou y a-t-il une période où des disponibilités pourraient s'ouvrir ? Je pose la question car je serai à nouveau en tournée en 2027 et j'aimerais explorer si nous pourrions organiser quelque chose à ce moment-là.\n\nSi vous préférez ne pas être recontacté, faites-le moi savoir et je vous retirerai de ma liste.\n\nCordialement,\nChristian Grosselfinger\nwww.christiangrosselfinger.com\ninfo@christiangrosselfinger.com\n+39 324 6097709",
}

def capacity_full_reply(venue, lang):
    return CAPACITY_FULL_TMPL.get(lang, CAPACITY_FULL_TMPL["en"]).format(venue=venue)

QUESTION_PROMPT = """Reply on behalf of Christian Grosselfinger to a venue asking a basic question.

<profile>{profile}</profile>
<question>{question}</question>

Reply in {language}. Formal address (Sie/Lei/vous). Sign as:
Christian Grosselfinger
www.christiangrosselfinger.com
info@christiangrosselfinger.com
+39 324 6097709
Body only, no subject line."""

def rejection_reply(venue, lang):
    return REJECTION_TMPL.get(lang, REJECTION_TMPL["en"]).format(venue=venue)

def question_reply(client, question, lang):
    lang_name = {"en":"English","de":"German","it":"Italian","fr":"French","es":"Spanish","pt":"Portuguese"}.get(lang,"English")
    resp = client.messages.create(
        model="claude-sonnet-4-6", max_tokens=600,
        messages=[{"role":"user","content":QUESTION_PROMPT.format(
            profile=ARTIST_PROFILE, question=question[:2000], language=lang_name)}],
    )
    return resp.content[0].text.strip()

# ── CSV helpers ───────────────────────────────────────────────────────────────

def update_all_csvs(email, status, snippet):
    for path in [VENUES_CSV] + list(LEG_DIR.glob("*.csv")):
        if not path.exists():
            continue
        rows, changed = [], False
        with open(path, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            fields = reader.fieldnames or []
            for row in reader:
                if row.get("EMAIL", "").strip().lower() == email.lower():
                    row["LEAD_STATUS"] = status
                    row["VENUE_REPLY"] = snippet[:200]
                    changed = True
                rows.append(row)
        if changed:
            with open(path, "w", newline="", encoding="utf-8") as f:
                csv.DictWriter(f, fieldnames=fields).writeheader() or None
                w = csv.DictWriter(f, fieldnames=fields)
                w.writeheader()
                w.writerows(rows)

def update_wrong_show_in_csvs(email: str, rejected_show: str, snippet: str):
    """Mark show as wrong fit and record which show was rejected for this venue."""
    other_shows = [s for s in ["Cello Storm", "Epic Scores Live", "Romantic Cello"] if s != rejected_show]
    suggest = ", ".join(other_shows)
    for path in [VENUES_CSV] + list(LEG_DIR.glob("*.csv")):
        if not path.exists():
            continue
        rows, changed = [], False
        with open(path, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            fields = reader.fieldnames or []
            for row in reader:
                if row.get("EMAIL", "").strip().lower() == email.lower():
                    row["LEAD_STATUS"] = "Flag for Christian"
                    row["VENUE_REPLY"] = snippet[:200]
                    row["SUGGEST_FOR"] = suggest
                    row["NOTES"] = f"Show '{rejected_show}' flagged as wrong fit. Try: {suggest} next tour."
                    changed = True
                rows.append(row)
        if changed:
            with open(path, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=fields)
                w.writeheader()
                w.writerows(rows)

def update_email_in_csvs(old_email, new_email, note):
    for path in [VENUES_CSV] + list(LEG_DIR.glob("*.csv")):
        if not path.exists():
            continue
        rows, changed = [], False
        with open(path, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            fields = reader.fieldnames or []
            for row in reader:
                if row.get("EMAIL", "").strip().lower() == old_email.lower():
                    row["EMAIL"] = new_email
                    row["VENUE_REPLY"] = note
                    changed = True
                rows.append(row)
        if changed:
            with open(path, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=fields)
                w.writeheader()
                w.writerows(rows)

def get_csv_contact(email):
    with open(VENUES_CSV, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row.get("EMAIL", "").strip().lower() == email.lower():
                return row.get("CONTACT", "").strip()
    return ""

def get_original_sent(email):
    last = None
    with open(EMAIL_LOG, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row["Email"].strip().lower() == email.lower():
                last = (row["Subject"].strip(), row["Body"].strip())
    return last

STATUS_MAP = {
    "REJECTION":      "Declined",
    "CAPACITY_FULL":  "Follow up 2027",
    "WRONG_SHOW":     "Flag for Christian",
    "STANDBY":        "No reply — recontact next tour",
    "BASIC_QUESTION": "Replied",
    "BOOKING":        "Interested — action needed",
    "FEE":            "Flag for Christian",
    "VENUE_COST":     "Flag for Christian",
    "NEGOTIATION":    "Flag for Christian",
    "EMAIL_CHANGED":  "Resent to new address",
    "AMBIGUOUS":      "Flag for Christian",
    "DO_NOT_CONTACT": "Do Not Contact",
}

def get_status(category: str) -> str:
    return STATUS_MAP.get(category, "Flag for Christian")

VENUE_COST_TMPL = {
    "en": "Thank you so much for your detailed response and for being open to hosting a performance — I truly appreciate it.\n\nI want to be transparent: as an independent solo artist, I'm not in a position to invest {amount} upfront without any guarantee of return. I hope you understand — it's not a question of willingness, but of the financial reality of touring independently.\n\nI'd love to find a solution that works for both of us. Would you be open to a ticket split instead? We could agree on a percentage of the ticket revenue shared between us, so both sides benefit from a successful evening and neither takes on all the risk.\n\nI'm genuinely excited about performing at {venue} and I hope we can find a way to make it work.\n\nWarm regards,\nChristian Grosselfinger\ninfo@christiangrosselfinger.com",
    "de": "Vielen Dank für Ihre ausführliche Antwort und dafür, dass Sie offen für eine Zusammenarbeit sind — das weiß ich sehr zu schätzen.\n\nIch möchte ehrlich sein: Als unabhängiger Soloartist bin ich nicht in der Lage, {amount} im Voraus zu investieren, ohne eine Garantie zu haben. Ich hoffe, Sie verstehen das — es ist keine Frage des Willens, sondern der finanziellen Realität einer unabhängigen Tournee.\n\nIch würde gerne eine Lösung finden, die für uns beide funktioniert. Wären Sie offen für eine Ticketbeteiligung? Wir könnten einen Prozentsatz der Ticketeinnahmen aufteilen, sodass beide Seiten von einem erfolgreichen Abend profitieren.\n\nIch freue mich wirklich auf einen Auftritt bei {venue} und hoffe, dass wir einen Weg finden.\n\nMit freundlichen Grüßen,\nChristian Grosselfinger\ninfo@christiangrosselfinger.com",
    "it": "Grazie mille per la sua risposta dettagliata e per essere aperto ad ospitare uno spettacolo — lo apprezzo davvero.\n\nVoglio essere trasparente: come artista solista indipendente, non sono in grado di investire {amount} in anticipo senza alcuna garanzia di rientro. Spero capisca — non è una questione di volontà, ma della realtà finanziaria di un tour indipendente.\n\nMi piacerebbe trovare una soluzione che funzioni per entrambi. Sarebbe disposto a considerare una divisione dei proventi dei biglietti? Potremmo concordare una percentuale delle entrate, in modo che entrambe le parti traggano vantaggio da una serata di successo.\n\nSono davvero entusiasta di esibirmi a {venue} e spero che possiamo trovare un modo per realizzarlo.\n\nCordiali saluti,\nChristian Grosselfinger\ninfo@christiangrosselfinger.com",
    "fr": "Merci beaucoup pour votre réponse détaillée et pour votre ouverture à accueillir un spectacle — je l'apprécie vraiment.\n\nJe veux être transparent : en tant qu'artiste solo indépendant, je ne suis pas en mesure d'investir {amount} à l'avance sans aucune garantie de retour. J'espère que vous comprendrez — ce n'est pas une question de volonté, mais de la réalité financière d'une tournée indépendante.\n\nJ'aimerais trouver une solution qui fonctionne pour nous deux. Seriez-vous ouvert à un partage des recettes ? Nous pourrions convenir d'un pourcentage des revenus des billets, afin que les deux parties bénéficient d'une soirée réussie.\n\nJe suis vraiment enthousiaste à l'idée de me produire à {venue} et j'espère que nous pourrons trouver un moyen d'y parvenir.\n\nCordialement,\nChristian Grosselfinger\ninfo@christiangrosselfinger.com",
}

def venue_cost_reply(venue: str, amount_val, language: str) -> str:
    amount_str = f"€{int(amount_val)}" if amount_val else "this amount"
    lang = language if language in VENUE_COST_TMPL else "en"
    return VENUE_COST_TMPL[lang].format(venue=venue, amount=amount_str)

# ── Bounce email lookup ───────────────────────────────────────────────────────

def append_note_in_csvs(email: str, note: str) -> None:
    """Append a note to the NOTES field for a given email across all CSVs."""
    for path in [VENUES_CSV] + list(LEG_DIR.glob("*.csv")):
        if not path.exists():
            continue
        rows, changed = [], False
        with open(path, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            fields = reader.fieldnames or []
            for row in reader:
                if row.get("EMAIL", "").strip().lower() == email.lower():
                    existing = row.get("NOTES", "")
                    row["NOTES"] = (existing + " | " + note).strip(" |") if existing else note
                    changed = True
                rows.append(row)
        if changed:
            with open(path, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=fields)
                w.writeheader()
                w.writerows(rows)


def search_correct_email(venue_name: str, original_email: str) -> list[str]:
    """Search DuckDuckGo for a replacement email when the original is invalid."""
    try:
        domain = original_email.split("@")[-1] if "@" in original_email else ""
        resp = requests.get(
            "https://html.duckduckgo.com/html/",
            params={"q": f'"{venue_name}" email contact'},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=10,
        )
        NOISE_DOMAINS = {
            "duckduckgo.com", "w3.org", "schema.org", "example.com", "sentry.io",
            "cloudflare.com", "googleapis.com", "gstatic.com", "facebook.com",
            "instagram.com", "twitter.com", "youtube.com", "linkedin.com",
        }
        NOISE_PATTERNS = ("bund.de", "sachsen.de", "bayern.de", "nrw.de", "hamburg.de",
                          "berlin.de", "hessen.de", "gov.", ".gov", "poststelle@")
        seen, same_domain, other = set(), [], []
        for e in re.findall(r"[\w.+-]+@[\w.-]+\.[a-z]{2,}", resp.text):
            e = e.lower()
            if e == original_email.lower():
                continue
            dom = e.split("@")[-1]
            if dom in NOISE_DOMAINS:
                continue
            if any(p in e for p in NOISE_PATTERNS):
                continue
            if e in seen:
                continue
            seen.add(e)
            if dom == domain:
                same_domain.append(e)
            else:
                other.append(e)
        # Same-domain matches first; if none, fall back to others
        results = same_domain[:3] or other[:3]
        return results
    except Exception:
        return []


def scan_invalid_emails(flagged: list) -> None:
    """For every Invalid email row not yet searched, look up a replacement online."""
    all_csvs = [VENUES_CSV] + list(LEG_DIR.glob("*.csv"))
    searched_this_run: set[str] = set()  # avoid searching same email twice across files
    for path in all_csvs:
        if not path.exists():
            continue
        with open(path, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        if not rows:
            continue
        fields = list(rows[0].keys())
        changed = False
        for row in rows:
            if row.get("LEAD_STATUS", "").lower() != "invalid email":
                continue
            notes = row.get("NOTES", "")
            if "Online search:" in notes:
                continue  # Already searched
            name  = row.get("NAME", "").strip()
            email = row.get("EMAIL", "").strip()
            if not name or not email:
                continue
            if email.lower() in searched_this_run:
                continue  # Already searched this run (venue appears in multiple files)
            searched_this_run.add(email.lower())
            print(f"  🔍 Looking up: {name}")
            candidates = search_correct_email(name, email)
            date_str = datetime.now().strftime("%Y-%m-%d")
            if candidates:
                note = f"Online search: {date_str} — candidates: {', '.join(candidates)}"
                flagged.append({
                    "venue": name, "email": email, "original_email": email,
                    "category": "BOUNCE — candidate(s) found online",
                    "summary": f"Invalid email. Found {len(candidates)} candidate(s): {', '.join(candidates)}",
                    "body": "", "proposed_reply": None, "reply_subject": None,
                    "thread_id": None, "in_reply_to": None, "references": None,
                    "msg_id": None, "language": "en",
                })
                print(f"      → {', '.join(candidates)}")
            else:
                note = f"Online search: {date_str} — no results"
                print(f"      → No email found online")
            row["NOTES"] = (notes + " | " + note).strip(" |") if notes else note
            changed = True
            time.sleep(0.5)
        if changed:
            with open(path, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=fields)
                w.writeheader()
                w.writerows(rows)


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    print(f"[{datetime.now():%H:%M:%S}] Starting reply agent...")
    speak("Reply agent started. Checking your inbox now.")

    creds    = get_credentials()
    service  = build("gmail", "v1", credentials=creds)
    client   = anthropic.Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))
    label_id = get_or_create_label(service)

    cached = load_campaign_index_cache()
    if cached:
        thread_map, subject_map, domain_map, last_updated = cached
        print(f"  Cache hit — incremental fetch since {last_updated[:10]}")
        new_tm, new_sm, new_dm = build_campaign_index(service, since_dt=last_updated)
        thread_map.update(new_tm)
        subject_map.update(new_sm)
        domain_map.update(new_dm)
    else:
        print(f"  No cache — full scan of sent folder (first run)")
        thread_map, subject_map, domain_map = build_campaign_index(service)
    save_campaign_index_cache(thread_map, subject_map, domain_map)

    processed = load_processed()

    print(f"  Campaign index: {len(thread_map)} threads, {len(subject_map)} subjects")
    print(f"  Already processed: {len(processed)}")

    inbox = service.users().messages().list(userId="me", labelIds=["INBOX"], maxResults=100).execute()
    messages = inbox.get("messages", [])
    print(f"  Inbox messages: {len(messages)}")

    auto_replied  = []
    flagged       = []
    email_updated = []
    new_processed = set()
    campaign      = load_campaign_emails()

    for ref in messages:
        msg_id = ref["id"]
        if msg_id in processed:
            continue

        msg         = service.users().messages().get(userId="me", id=msg_id, format="full").execute()
        from_hdr    = get_header(msg, "from")
        subject     = get_header(msg, "subject")
        msg_id_hdr  = get_header(msg, "message-id")
        references  = get_header(msg, "references")
        thread_id   = msg.get("threadId")
        body        = get_body(msg)

        attachments = get_attachments(service, msg_id, msg)
        if attachments:
            att_text = "\n\n".join(
                f"[Attachment: {a['filename']}]\n{a['text'][:2000]}" for a in attachments
            )
            body = body + "\n\n" + att_text if body else att_text
            print(f"    📎 {len(attachments)} attachment(s): {[a['filename'] for a in attachments]}")

        is_bounce = (
            "mailer-daemon" in from_hdr.lower()
            or "postmaster@" in from_hdr.lower()
            or "delivery status notification" in subject.lower()
            or "mail delivery" in subject.lower()
            or "undeliverable" in subject.lower()
        )

        # Match to campaign
        matched = match_message(ref, thread_map, subject_map, domain_map, subject, from_hdr)

        if not matched and is_bounce and body:
            for addr in re.findall(r"[\w.+-]+@[\w.-]+\.[a-z]{2,}", body):
                if addr.lower() in campaign:
                    matched = (campaign[addr.lower()], addr.lower())
                    break

        # Unknown sender — ask Claude to identify the venue from email content
        if not matched and not is_bounce and body:
            matched = identify_venue_from_body(client, body, subject, from_hdr, campaign)
            if matched:
                print(f"    🔍 Unknown sender — identified as [{matched[0]}] via content match")

        if not matched:
            continue

        venue_name, original_recipient = matched
        m = re.search(r"[\w.+-]+@[\w.-]+\.[a-z]{2,}", from_hdr, re.IGNORECASE)
        sender_email = m.group(0).lower() if m else original_recipient

        print(f"\n  [{venue_name}] from {sender_email}")

        new_processed.add(msg_id)

        # ── Bounce ────────────────────────────────────────────────────────────
        if is_bounce:
            candidates = search_correct_email(venue_name, original_recipient)
            date_str = datetime.now().strftime("%Y-%m-%d")
            update_all_csvs(original_recipient, "Invalid email", "Delivery failed")
            archive(service, msg_id, label_id)
            if candidates:
                append_note_in_csvs(original_recipient, f"Online search: {date_str} — candidates: {', '.join(candidates)}")
                flagged.append({
                    "venue": venue_name, "email": original_recipient, "original_email": original_recipient,
                    "category": "BOUNCE — candidate(s) found online",
                    "summary": f"Delivery failed. Online search found {len(candidates)} candidate(s): {', '.join(candidates)}",
                    "body": "", "proposed_reply": None, "reply_subject": None,
                    "thread_id": None, "in_reply_to": None, "references": None,
                    "msg_id": msg_id, "language": "en",
                })
                print(f"    ✗ Bounce — marked Invalid email, {len(candidates)} candidate(s) found: {', '.join(candidates)}")
            else:
                append_note_in_csvs(original_recipient, f"Online search: {date_str} — no results")
                auto_replied.append((venue_name, original_recipient, "BOUNCE", "Delivery failed — no replacement found online"))
                print(f"    ✗ Bounce — marked Invalid email, no replacement found online")
            time.sleep(0.3)
            continue

        if not body.strip():
            continue

        # ── Classify ──────────────────────────────────────────────────────────
        thread_history = get_thread_history(service, thread_id, msg_id)
        result   = classify(client, body, thread_history)
        category = result["category"]
        language = result.get("language", "en")
        summary  = result.get("summary", "")
        snippet  = body[:200].replace("\n", " ")

        print(f"    → {category} ({language}): {summary}")

        # ── Handle ────────────────────────────────────────────────────────────
        # NOTE: NO emails are ever sent automatically. Every proposed reply is
        # collected into flagged[] and shown to Christian for approval first.
        # Only bounces, standby, and do-not-contact are silently archived (no reply sent).

        reply_subj = subject if subject.lower().startswith("re:") else f"Re: {subject}"

        if category == "STANDBY":
            update_all_csvs(original_recipient, get_status(category), snippet)
            archive(service, msg_id, label_id)
            auto_replied.append((venue_name, sender_email, category, summary))
            print(f"    ✓ Standby — no reply sent, archived, marked for next tour")

        elif category == "DO_NOT_CONTACT":
            # Venue asked to be removed — NO reply, just mark and archive silently
            update_all_csvs(original_recipient, get_status(category), snippet)
            archive(service, msg_id, label_id)
            auto_replied.append((venue_name, sender_email, category, summary))
            print(f"    ✓ Do Not Contact — no reply sent, marked in CSV, archived")

        elif category == "REJECTION":
            draft = rejection_reply(venue_name, language)
            update_all_csvs(original_recipient, get_status(category), snippet)
            flagged.append({
                "venue": venue_name, "email": sender_email, "original_email": original_recipient,
                "category": category, "summary": summary, "body": body,
                "proposed_reply": draft, "reply_subject": reply_subj,
                "thread_id": thread_id, "in_reply_to": msg_id_hdr, "references": references,
                "msg_id": msg_id, "language": language,
            })
            print(f"    ⚑ Rejection — draft reply ready, waiting for Christian's approval")

        elif category == "CAPACITY_FULL":
            update_all_csvs(original_recipient, "Flag for Christian", snippet)
            flagged.append({
                "venue": venue_name, "email": sender_email, "original_email": original_recipient,
                "category": category, "summary": summary, "body": body,
                "proposed_reply": None, "reply_subject": reply_subj,
                "thread_id": thread_id, "in_reply_to": msg_id_hdr, "references": references,
                "msg_id": msg_id, "language": language,
            })
            print(f"    ⚑ Capacity full — flagged for Christian")

        elif category == "BASIC_QUESTION":
            draft = question_reply(client, body, language)
            update_all_csvs(original_recipient, get_status(category), snippet)
            flagged.append({
                "venue": venue_name, "email": sender_email, "original_email": original_recipient,
                "category": category, "summary": summary, "body": body,
                "proposed_reply": draft, "reply_subject": reply_subj,
                "thread_id": thread_id, "in_reply_to": msg_id_hdr, "references": references,
                "msg_id": msg_id, "language": language,
            })
            print(f"    ⚑ Basic question — draft reply ready, waiting for Christian's approval")

        elif category == "VENUE_COST":
            fee_amount = result.get("venue_fee_amount")
            draft = venue_cost_reply(venue_name, fee_amount, language) if fee_amount and float(fee_amount) > 300 else None
            fee_label = f"€{int(float(fee_amount))}" if fee_amount else "unknown amount"
            update_all_csvs(original_recipient, "Flag for Christian", snippet)
            flagged.append({
                "venue": venue_name, "email": sender_email, "original_email": original_recipient,
                "category": category,
                "summary": f"{summary} | Rental fee: {fee_label}",
                "body": body,
                "proposed_reply": draft, "reply_subject": reply_subj,
                "thread_id": thread_id, "in_reply_to": msg_id_hdr, "references": references,
                "msg_id": msg_id, "language": language,
            })
            if draft:
                print(f"    ⚑ Venue fee {fee_label} — ticket-split draft ready, waiting for Christian's approval")
            else:
                print(f"    ⚑ Venue cost ({fee_label}) — flagged for Christian")

        elif category == "EMAIL_CHANGED":
            new_email   = (result.get("new_email") or "").strip().lower()
            new_contact = (result.get("new_contact") or "").strip()

            if not new_email:
                update_all_csvs(original_recipient, "Flag for Christian", snippet)
                flagged.append({
                    "venue": venue_name, "email": sender_email, "original_email": original_recipient,
                    "category": "EMAIL_CHANGED — no new email found", "summary": summary, "body": body,
                    "proposed_reply": None, "reply_subject": None,
                    "thread_id": thread_id, "in_reply_to": msg_id_hdr, "references": references,
                    "msg_id": msg_id, "language": language,
                })
                print(f"    ⚑ No new email extracted — flagged")
            else:
                old_contact  = get_csv_contact(original_recipient)
                contact_note = ""
                if new_contact and old_contact and new_contact.lower() != old_contact.lower():
                    contact_note = f" (contact changed: was '{old_contact}', now '{new_contact}')"
                elif new_contact and not old_contact:
                    contact_note = f" (new contact: {new_contact})"

                update_email_in_csvs(original_recipient, new_email, f"Email changed to {new_email}{contact_note}")
                original_pitch = get_original_sent(original_recipient)
                email_updated.append((venue_name, original_recipient, new_email, contact_note, False))

                flagged.append({
                    "venue": venue_name, "email": new_email, "original_email": original_recipient,
                    "category": category,
                    "summary": f"Old address discontinued. New: {new_email}{contact_note}. Re-send original pitch?",
                    "body": body,
                    "proposed_reply": original_pitch[1] if original_pitch else None,
                    "reply_subject": original_pitch[0] if original_pitch else None,
                    "thread_id": None, "in_reply_to": None, "references": None,
                    "msg_id": msg_id, "language": language,
                    "resend_to_new_address": True,
                })
                archive(service, msg_id, label_id)
                print(f"    ⚑ Email changed to {new_email}{contact_note} — waiting for Christian to approve re-send")

        elif category == "WRONG_SHOW":
            sent = get_original_sent(original_recipient)
            rejected_show = "Unknown show"
            if sent:
                for show in ["Cello Storm", "Epic Scores Live", "Romantic Cello"]:
                    if show.lower() in sent[0].lower() or show.lower() in sent[1].lower()[:300]:
                        rejected_show = show
                        break
            other_shows = [s for s in ["Cello Storm", "Epic Scores Live", "Romantic Cello"] if s != rejected_show]
            update_wrong_show_in_csvs(original_recipient, rejected_show, snippet)
            flagged.append({
                "venue": venue_name, "email": sender_email, "original_email": original_recipient,
                "category": category,
                "summary": f"{summary} | Show sent: {rejected_show} | Try next tour: {', '.join(other_shows)}",
                "body": body,
                "proposed_reply": None, "reply_subject": reply_subj,
                "thread_id": thread_id, "in_reply_to": msg_id_hdr, "references": references,
                "msg_id": msg_id, "language": language,
            })
            print(f"    ⚑ Wrong show (sent: {rejected_show}) — flagged, SUGGEST_FOR updated")

        else:
            # BOOKING, FEE, NEGOTIATION, AMBIGUOUS — leave in inbox unread
            update_all_csvs(original_recipient, get_status(category), snippet)
            flagged.append({
                "venue": venue_name, "email": sender_email, "original_email": original_recipient,
                "category": category, "summary": summary, "body": body,
                "proposed_reply": None, "reply_subject": reply_subj,
                "thread_id": thread_id, "in_reply_to": msg_id_hdr, "references": references,
                "msg_id": msg_id, "language": language,
            })
            print(f"    ⚑ Flagged — left in inbox unread")

        time.sleep(0.3)

    processed.update(new_processed)
    save_processed(processed)

    scan_invalid_emails(flagged)

    total = len(auto_replied) + len(flagged) + len(email_updated)
    print(f"\n  Done — {total} new ({len(auto_replied)} auto, {len(email_updated)} email updates, {len(flagged)} flagged)")

    if total == 0:
        print("  No new replies — skipping summary.")
        speak("No new replies found. All done.")
        return

    print(f"  Done — {total} new ({len(auto_replied)} auto, {len(email_updated)} email updates, {len(flagged)} flagged)")

    if flagged:
        speak(f"Done. {len(flagged)} {'email needs' if len(flagged) == 1 else 'emails need'} your attention.")
        print(f"\n  ── NEEDS YOUR ATTENTION ──")
        for item in flagged:
            venue = item["venue"]; email = item["email"]; cat = item["category"]
            summ = item["summary"]; full = item["body"]; draft = item.get("proposed_reply")
            print(f"  • {venue} <{email}>  [{cat}]")
            print(f"    {summ}")
            print(f"    {full.strip()[:300]}")
            if draft:
                print(f"\n    PROPOSED REPLY:")
                print(f"    To: {email}")
                print(f"    Subject: {item.get('reply_subject', '')}")
                print(f"    ---")
                for line in draft.strip().split("\n"):
                    print(f"    {line}")
                print(f"    ---")
            print()
            speak(f"{venue}: {summ}")

        # Save pending actions for reference
        pending_file = ROOT / "output" / "pending_actions.json"
        pending_file.parent.mkdir(parents=True, exist_ok=True)
        pending_file.write_text(json.dumps(flagged, indent=2, ensure_ascii=False))
    else:
        speak(f"Done. {len(auto_replied)} {'reply' if len(auto_replied) == 1 else 'replies'} handled automatically. Nothing needs your attention.")


if __name__ == "__main__":
    main()
