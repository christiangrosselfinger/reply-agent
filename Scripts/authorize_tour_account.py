"""
One-time authorization script for iamchristour@gmail.com (read-only).
Run this once to generate token_iamchristour.json.
"""

from pathlib import Path
from google_auth_oauthlib.flow import InstalledAppFlow

AGENT_ROOT   = Path(__file__).parent.parent.parent / "My first Agent"
CREDENTIALS  = AGENT_ROOT / "credentials.json"
TOKEN_FILE   = AGENT_ROOT / "token_iamchristour.json"

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]

def main():
    print("Opening browser — log in with iamchristour@gmail.com")
    flow = InstalledAppFlow.from_client_secrets_file(str(CREDENTIALS), SCOPES)
    creds = flow.run_local_server(port=0)
    TOKEN_FILE.write_text(creds.to_json())
    print(f"Authorization complete. Token saved to {TOKEN_FILE}")

if __name__ == "__main__":
    main()
