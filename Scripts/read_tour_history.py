"""
read_tour_history.py — reads iamchristour@gmail.com, extracts past venue
conversations, and proposes updates to venues_organised.csv.

Run AFTER authorize_tour_account.py has created token_iamchristour.json.
"""

from __future__ import annotations

import base64
import csv
import json
import re
import time
from pathlib import Path

import anthropic
from dotenv import load_dotenv
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

# ── Paths ─────────────────────────────────────────────────────────────────────

ROOT       = Path(__file__).parent.parent
AGENT_ROOT = ROOT.parent / "My first Agent"

load_dotenv(AGENT_ROOT / ".env")

TOKEN_FILE  = AGENT_ROOT / "token_iamchristour.json"
VENUES_CSV  = AGENT_ROOT / "output" / "venues_organised.csv"
RAW_OUTPUT  = AGENT_ROOT / "output" / "tour_history_raw.json"

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]

MY_EMAILS = {"iamchristour@gmail.com", "info@christiangrosselfinger.com",
             "chriskomposer@gmail.com", "chriskomposer@hotmail.com"}

CHECKPOINT_FILE = AGENT_ROOT / "output" / "tour_history_checkpoint.json"

# ── Auth ──────────────────────────────────────────────────────────────────────

def get_service():
    creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)
    if not creds.valid and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        TOKEN_FILE.write_text(creds.to_json())
    return build("gmail", "v1", credentials=creds)


# ── Gmail helpers ─────────────────────────────────────────────────────────────

def get_header(msg: dict, name: str) -> str:
    for h in msg["payload"].get("headers", []):
        if h["name"].lower() == name.lower():
            return h["value"]
    return ""


def decode_body(data: str) -> str:
    return base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")


def strip_html(html: str) -> str:
    html = re.sub(r"<br\s*/?>", "\n", html, flags=re.IGNORECASE)
    html = re.sub(r"<li[^>]*>", "\n• ", html, flags=re.IGNORECASE)
    return re.sub(r"[ \t]+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


def get_body(msg: dict) -> str:
    def _walk(payload):
        mime = payload.get("mimeType", "")
        data = payload.get("body", {}).get("data", "")
        if mime == "text/plain" and data:
            return decode_body(data)
        if mime == "text/html" and data:
            return strip_html(decode_body(data))
        for part in payload.get("parts", []):
            result = _walk(part)
            if result:
                return result
        return ""
    return _walk(msg["payload"])


def list_all_thread_ids(service) -> list[str]:
    """Fetch all thread IDs from the account (inbox + sent)."""
    thread_ids: list[str] = []
    page_token = None
    print("Fetching thread list from iamchristour@gmail.com ...")
    while True:
        params = {"userId": "me", "maxResults": 500}
        if page_token:
            params["pageToken"] = page_token
        resp = service.users().threads().list(**params).execute()
        for t in resp.get("threads", []):
            thread_ids.append(t["id"])
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
        time.sleep(0.1)
    print(f"  Found {len(thread_ids)} threads total.")
    return thread_ids


def fetch_thread(service, thread_id: str) -> dict | None:
    try:
        return service.users().threads().get(
            userId="me", id=thread_id, format="full"
        ).execute()
    except Exception:
        return None


# ── Venue CSV helpers ─────────────────────────────────────────────────────────

def load_venues() -> list[dict]:
    with open(VENUES_CSV, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def emails_from_venues(venues: list[dict]) -> dict[str, dict]:
    """Return {normalised_email: venue_row}."""
    mapping: dict[str, dict] = {}
    for v in venues:
        e = (v.get("EMAIL") or "").strip().lower()
        if e:
            mapping[e] = v
    return mapping


def domain_of(email: str) -> str:
    parts = email.split("@")
    return parts[1].lower() if len(parts) == 2 else ""


# ── Thread analysis ───────────────────────────────────────────────────────────

def thread_participants(thread: dict) -> set[str]:
    emails: set[str] = set()
    for msg in thread.get("messages", []):
        for hdr in ("from", "to", "cc"):
            val = get_header(msg, hdr)
            for addr in re.findall(r"[\w.+%-]+@[\w.-]+\.\w+", val):
                emails.add(addr.lower())
    return emails


def thread_subject(thread: dict) -> str:
    for msg in thread.get("messages", []):
        s = get_header(msg, "subject")
        if s:
            return s
    return "(no subject)"


def thread_text(thread: dict) -> str:
    parts: list[str] = []
    for msg in thread.get("messages", []):
        sender = get_header(msg, "from")
        date   = get_header(msg, "date")
        body   = get_body(msg)
        if body.strip():
            label = "Christian" if any(
                e in sender.lower() for e in MY_EMAILS
            ) else "Venue"
            parts.append(f"[{label}] ({date})\n{body[:2000]}")
    return "\n\n---\n\n".join(parts)


def last_date(thread: dict) -> str:
    dates: list[str] = []
    for msg in thread.get("messages", []):
        d = get_header(msg, "date")
        if d:
            dates.append(d)
    return dates[-1] if dates else ""


# ── Claude helpers ─────────────────────────────────────────────────────────────

FILTER_PROMPT = """You are checking whether an email thread is a venue booking conversation.
Sender: {sender}
Subject: {subject}
First 300 chars of body: {snippet}

Is this a conversation with a music venue, concert venue, bar, club, theatre, festival, church,
cultural centre, or event space about performing? Answer YES or NO only."""

EXTRACT_PROMPT = """You are analysing past tour email correspondence for musician Christian Grosselfinger.
Thread participants: {participants}
Subject: {subject}

Full conversation:
{thread_text}

Extract the following as JSON (no markdown, no code block — raw JSON only):
{{
  "venue_name": "...",
  "contact_name": "...",
  "contact_email": "...",
  "city": "...",
  "country": "...",
  "outcome": "...",
  "fee_paid": "...",
  "capacity": "...",
  "notes": "...",
  "last_contact_date": "..."
}}

Rules:
- outcome: one of performed / declined / no_reply / interested / unknown
- fee_paid: amount with currency if mentioned, else null
- capacity: integer if mentioned, else null
- notes: max 2 sentences, useful facts for future booking (best show for this venue, preferred contact, access, etc)
- last_contact_date: YYYY-MM-DD of most recent message
- contact_email: the venue's email (not Christian's)
- If info is not available use null
"""


SKIP_KEYWORDS = {
    "invoice", "rechnung", "fattura", "receipt", "quittung",
    "newsletter", "unsubscribe", "abmelden", "subscription",
    "noreply", "no-reply", "donotreply",
    "bank", "payment confirmation", "order confirmation",
    "password", "verify your", "confirm your email",
    "linkedin", "facebook", "twitter", "instagram notification",
    "booking.com", "airbnb", "tripadvisor",
    "spam", "out of office", "abwesenheit", "fuori ufficio",
}

def is_obvious_non_venue(sender: str, subject: str) -> bool:
    text = (sender + " " + subject).lower()
    return any(kw in text for kw in SKIP_KEYWORDS)


def is_venue_thread(client: anthropic.Anthropic, sender: str, subject: str, snippet: str) -> bool:
    prompt = FILTER_PROMPT.format(sender=sender, subject=subject, snippet=snippet[:300])
    for attempt in range(3):
        try:
            resp = client.messages.create(
                model="claude-haiku-4-5-20251001",
                max_tokens=10,
                messages=[{"role": "user", "content": prompt}],
                timeout=30,
            )
            return resp.content[0].text.strip().upper().startswith("YES")
        except (anthropic.APITimeoutError, anthropic.APIConnectionError):
            if attempt < 2:
                time.sleep(5 * (attempt + 1))
                continue
            return False


def extract_venue_info(client: anthropic.Anthropic, participants: str,
                       subject: str, text: str) -> dict | None:
    prompt = EXTRACT_PROMPT.format(
        participants=participants, subject=subject,
        thread_text=text[:3000],
    )
    for attempt in range(3):
        try:
            resp = client.messages.create(
                model="claude-haiku-4-5-20251001",
                max_tokens=400,
                messages=[{"role": "user", "content": prompt}],
                timeout=60,
            )
            raw = resp.content[0].text.strip()
            try:
                return json.loads(raw)
            except json.JSONDecodeError:
                m = re.search(r"\{.*\}", raw, re.DOTALL)
                if m:
                    try:
                        return json.loads(m.group())
                    except Exception:
                        pass
            return None
        except (anthropic.APITimeoutError, anthropic.APIConnectionError):
            if attempt < 2:
                time.sleep(5 * (attempt + 1))
                continue
            return None


# ── CSV update helpers ─────────────────────────────────────────────────────────

def append_note(existing: str, new_note: str) -> str:
    if not existing:
        return new_note
    if new_note in existing:
        return existing
    return f"{existing.strip()} | {new_note}"


def apply_updates(venues: list[dict], updates: list[dict], new_rows: list[dict]) -> list[dict]:
    """Apply proposed updates in-place, then append new rows."""
    email_index = {(v.get("EMAIL") or "").strip().lower(): i for i, v in enumerate(venues)}
    name_index  = {(v.get("NAME") or "").strip().lower(): i for i, v in enumerate(venues)}

    for upd in updates:
        idx = None
        e = (upd.get("contact_email") or "").strip().lower()
        n = (upd.get("venue_name") or "").strip().lower()
        if e and e in email_index:
            idx = email_index[e]
        elif n and n in name_index:
            idx = name_index[n]
        if idx is None:
            continue
        row = venues[idx]
        if upd.get("contact_name"):
            row["CONTACT"] = upd["contact_name"]
        if upd.get("contact_email") and not row.get("EMAIL"):
            row["EMAIL"] = upd["contact_email"]
        note = _build_note(upd)
        if note:
            row["NOTES"] = append_note(row.get("NOTES", ""), note)
        if upd.get("outcome") == "performed":
            row["LEAD_STATUS"] = "Past venue"

    fieldnames = list(venues[0].keys()) if venues else []
    for nr in new_rows:
        row: dict = {k: "" for k in fieldnames}
        row["NAME"]        = nr.get("venue_name", "")
        row["EMAIL"]       = nr.get("contact_email", "")
        row["CONTACT"]     = nr.get("contact_name", "")
        row["CITY"]        = nr.get("city", "")
        row["COUNTRY"]     = nr.get("country", "")
        row["LEAD_STATUS"] = "Past venue" if nr.get("outcome") == "performed" else "Not contacted"
        row["NOTES"]       = _build_note(nr)
        venues.append(row)

    return venues


def _build_note(info: dict) -> str:
    parts: list[str] = []
    if info.get("outcome") and info["outcome"] != "unknown":
        parts.append(f"Past outcome: {info['outcome']}")
    if info.get("fee_paid"):
        parts.append(f"fee {info['fee_paid']}")
    if info.get("capacity"):
        parts.append(f"capacity ~{info['capacity']}")
    if info.get("notes"):
        parts.append(info["notes"])
    if info.get("last_contact_date"):
        parts.append(f"last contact {info['last_contact_date']}")
    return " | ".join(parts)


def save_venues(venues: list[dict]):
    fieldnames = list(venues[0].keys())
    with open(VENUES_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(venues)


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    client  = anthropic.Anthropic()
    service = get_service()
    venues  = load_venues()
    email_map   = emails_from_venues(venues)
    known_names = {(v.get("NAME") or "").strip().lower() for v in venues}
    known_domains = {domain_of(e) for e in email_map if e}

    thread_ids = list_all_thread_ids(service)

    # ── Load checkpoint if exists ─────────────────────────────────────────────
    checkpoint: dict = {}
    if CHECKPOINT_FILE.exists():
        try:
            checkpoint = json.loads(CHECKPOINT_FILE.read_text())
            print(f"Resuming from checkpoint — {len(checkpoint.get('results', []))} results already saved, "
                  f"last thread index {checkpoint.get('last_index', 0)}")
        except Exception:
            checkpoint = {}

    results: list[dict] = checkpoint.get("results", [])
    done_ids: set[str]  = set(checkpoint.get("done_ids", []))
    skipped   = checkpoint.get("skipped", 0)
    processed = len(results)

    print(f"Analysing threads (this may take a few minutes)...\n")

    def save_checkpoint():
        CHECKPOINT_FILE.write_text(json.dumps(
            {"results": results, "done_ids": list(done_ids),
             "skipped": skipped, "last_index": i},
            ensure_ascii=False
        ))

    try:
        for i, tid in enumerate(thread_ids):
            if tid in done_ids:
                continue

            thread = fetch_thread(service, tid)
            done_ids.add(tid)
            if not thread:
                skipped += 1
                continue

            participants = thread_participants(thread)
            external = participants - MY_EMAILS
            if not external:
                skipped += 1
                continue

            subject = thread_subject(thread)
            text    = thread_text(thread)
            if not text.strip():
                skipped += 1
                continue

            # Fast keyword pre-filter — skip obvious non-venue threads
            first_external = next(iter(external), "")
            if is_obvious_non_venue(first_external, subject):
                skipped += 1
                continue

            # Check if any participant matches a known venue
            matched_venue = None
            for addr in external:
                if addr in email_map:
                    matched_venue = email_map[addr]
                    break
                d = domain_of(addr)
                if d and d in known_domains:
                    for e, v in email_map.items():
                        if domain_of(e) == d:
                            matched_venue = v
                            break

            is_venue = matched_venue is not None
            if not is_venue:
                snippet = text[:300]
                is_venue = is_venue_thread(client, first_external, subject, snippet)

            if not is_venue:
                skipped += 1
                continue

            # Extract structured info
            info = extract_venue_info(
                client,
                participants=", ".join(sorted(external)),
                subject=subject,
                text=text,
            )
            if not info:
                skipped += 1
                continue

            info["_matched_existing"] = matched_venue is not None
            if matched_venue:
                info["_existing_name"] = matched_venue.get("NAME", "")
            results.append(info)
            processed += 1

            if processed % 10 == 0:
                print(f"  Processed {processed} venue threads so far...")
                save_checkpoint()

            time.sleep(0.05)

    except anthropic.BadRequestError as e:
        if "credit balance is too low" in str(e):
            print(f"\n⚠️  API credits exhausted — progress saved to checkpoint.")
            print(f"   Top up credits at console.anthropic.com, then run this script again to resume.")
            save_checkpoint()
            return
        raise
    except KeyboardInterrupt:
        print(f"\n⚠️  Interrupted — saving checkpoint...")
        save_checkpoint()
        print(f"   Run the script again to resume from where you left off.")
        return

    # ── Save raw output and clear checkpoint ──────────────────────────────────
    RAW_OUTPUT.write_text(json.dumps(results, indent=2, ensure_ascii=False))
    if CHECKPOINT_FILE.exists():
        CHECKPOINT_FILE.unlink()
    print(f"\nRaw data saved to {RAW_OUTPUT}")

    # ── Split into updates vs new ──────────────────────────────────────────────
    updates  = [r for r in results if r.get("_matched_existing")]
    new_rows = [r for r in results if not r.get("_matched_existing")]

    # ── Summary ───────────────────────────────────────────────────────────────
    print(f"\n{'='*60}")
    print(f"SUMMARY — iamchristour@gmail.com tour history")
    print(f"{'='*60}")
    print(f"  Threads scanned  : {len(thread_ids)}")
    print(f"  Venue threads    : {processed}")
    print(f"  Skipped (non-venue / empty): {skipped}")
    print(f"\n  Updates to existing venues : {len(updates)}")
    print(f"  New venues to add          : {len(new_rows)}")

    if updates:
        print(f"\n── UPDATES TO EXISTING VENUES ──")
        for u in updates:
            note = _build_note(u)
            print(f"  • {u.get('_existing_name') or u.get('venue_name')} — {note or '(no note)'}")

    if new_rows:
        print(f"\n── NEW VENUES TO ADD ──")
        for n in new_rows:
            print(f"  • {n.get('venue_name')} ({n.get('city')}, {n.get('country')}) — {n.get('outcome')}")

    if not updates and not new_rows:
        print("\nNothing to update — all threads were non-venue or already up to date.")
        return

    # ── Confirm before writing ─────────────────────────────────────────────────
    print(f"\n{'='*60}")
    answer = input("Apply these updates to venues_organised.csv? (yes / no): ").strip().lower()
    if answer in ("yes", "y"):
        updated = apply_updates(venues, updates, new_rows)
        save_venues(updated)
        print(f"✓ venues_organised.csv updated — {len(updates)} rows updated, {len(new_rows)} rows added.")
    else:
        print("Skipped — no changes written. Raw data is in tour_history_raw.json for later.")


if __name__ == "__main__":
    main()
