"""
Sort emails in the 'Reply Agent' Gmail label into sub-labels based on LEAD_STATUS
from the venues CSV. Creates sub-labels if they don't exist.

Sub-label mapping:
  Declined                  → Reply Agent/Declined
  Replied                   → Reply Agent/Auto-replied
  Flag for Christian        → Reply Agent/Flagged
  Interested — action needed→ Reply Agent/Flagged
  Follow up 2027            → Reply Agent/Follow up 2027
  (anything else)           → Reply Agent/Other
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

ROOT       = Path(__file__).parent.parent
AGENT_ROOT = ROOT.parent / "My first Agent"
TOKEN_FILE = AGENT_ROOT / "token.json"
VENUES_CSV = AGENT_ROOT / "output" / "venues_organised.csv"
LEG_DIR    = AGENT_ROOT / "output" / "tour_2027"

PARENT_LABEL = "Reply Agent"

STATUS_TO_SUBLABEL = {
    "declined":                   "Declined",
    "replied":                    "Auto-replied",
    "flag for christian":         "Flagged",
    "interested — action needed": "Flagged",
    "interested - action needed": "Flagged",
    "follow up 2027":             "Follow up 2027",
    "wrong show":                 "Wrong Show",
    "invalid email":              "Bounced",
}

SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",
]


def get_service():
    creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
    if not creds.valid and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        TOKEN_FILE.write_text(creds.to_json())
    return build("gmail", "v1", credentials=creds)


def get_or_create_label(service, name: str, parent_id: str) -> str:
    existing = service.users().labels().list(userId="me").execute().get("labels", [])
    for lbl in existing:
        if lbl["name"] == name:
            return lbl["id"]
    created = service.users().labels().create(
        userId="me", body={"name": name, "labelListVisibility": "labelShow",
                           "messageListVisibility": "show"}
    ).execute()
    return created["id"]


def build_email_index(service, parent_label_id: str) -> dict[str, dict]:
    """Return {message_id: {sender, subject, label_ids}} for all Reply Agent emails."""
    index = {}
    page_token = None
    while True:
        kwargs = dict(userId="me", labelIds=[parent_label_id], maxResults=500)
        if page_token:
            kwargs["pageToken"] = page_token
        result = service.users().messages().list(**kwargs).execute()
        for m in result.get("messages", []):
            msg = service.users().messages().get(
                userId="me", id=m["id"], format="metadata",
                metadataHeaders=["From", "Subject"]
            ).execute()
            headers = {h["name"]: h["value"] for h in msg["payload"]["headers"]}
            frm = headers.get("From", "")
            # extract bare email address
            import re
            match = re.search(r"[\w.+-]+@[\w.-]+", frm)
            sender = match.group(0).lower() if match else frm.lower()
            index[m["id"]] = {
                "sender": sender,
                "subject": headers.get("Subject", ""),
                "label_ids": msg.get("labelIds", []),
            }
        page_token = result.get("nextPageToken")
        if not page_token:
            break
    return index


def build_status_map() -> dict[str, str]:
    """Return {email_address: LEAD_STATUS} from all venue CSVs."""
    status_map = {}
    sources = [VENUES_CSV] + list(LEG_DIR.glob("*.csv"))
    for path in sources:
        if not path.exists():
            continue
        with open(path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                email = (row.get("EMAIL") or row.get("email") or "").strip().lower()
                status = (row.get("LEAD_STATUS") or row.get("lead_status") or "").strip()
                if email and status:
                    status_map[email] = status
    return status_map


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", help="Only sort into this sub-label (e.g. Declined)")
    args = parser.parse_args()

    service = get_service()

    # resolve parent label ID
    all_labels = service.users().labels().list(userId="me").execute().get("labels", [])
    parent_id = next((l["id"] for l in all_labels if l["name"] == PARENT_LABEL), None)
    if not parent_id:
        print(f"Label '{PARENT_LABEL}' not found in Gmail. Nothing to sort.")
        sys.exit(0)

    # build sub-label IDs (create if missing)
    sublabel_ids: dict[str, str] = {}
    for sublabel in set(STATUS_TO_SUBLABEL.values()):
        full_name = f"{PARENT_LABEL}/{sublabel}"
        sublabel_ids[sublabel] = get_or_create_label(service, full_name, parent_id)
    other_id = get_or_create_label(service, f"{PARENT_LABEL}/Other", parent_id)

    # load venue statuses
    status_map = build_status_map()
    print(f"  Venue status map: {len(status_map)} entries")

    # fetch all Reply Agent emails
    emails = build_email_index(service, parent_id)
    print(f"  Reply Agent emails found: {len(emails)}")

    moved = 0
    skipped = 0
    for msg_id, info in emails.items():
        sender = info["sender"]
        current_labels = set(info["label_ids"])

        # skip if already in a sub-label
        if any(sid in current_labels for sid in sublabel_ids.values()) or other_id in current_labels:
            skipped += 1
            continue

        status = status_map.get(sender, "")
        # detect bounces by sender/subject before CSV lookup
        bounce_patterns = ("mailer-daemon", "postmaster", "mail delivery", "undelivered",
                           "delivery failure", "delivery status", "undeliverable")
        is_bounce = (
            any(p in info["sender"].lower() for p in bounce_patterns) or
            any(p in info["subject"].lower() for p in bounce_patterns)
        )
        if is_bounce:
            sublabel_key = "Bounced"
            target_id = sublabel_ids.get("Bounced", other_id)
            target_name = "Bounced"
        else:
            sublabel_key = STATUS_TO_SUBLABEL.get(status.lower(), None)
            target_id = sublabel_ids[sublabel_key] if sublabel_key else other_id
            target_name = sublabel_key or "Other"

        if args.only and target_name != args.only:
            skipped += 1
            continue

        service.users().messages().modify(
            userId="me", id=msg_id,
            body={"addLabelIds": [target_id], "removeLabelIds": [parent_id]}
        ).execute()
        print(f"  → [{target_name}] {sender} — {info['subject'][:60]}")
        moved += 1

    print(f"\nDone — {moved} sorted, {skipped} already in a sub-label.")


if __name__ == "__main__":
    main()
