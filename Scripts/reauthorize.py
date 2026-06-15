"""
Re-authorization helper — manual OAuth2, no PKCE.
Usage:
  Step 1 — python reauthorize.py url        → prints the auth URL
  Step 2 — python reauthorize.py CODE       → exchanges code and saves token
"""

import sys, json, urllib.parse, requests as req

CREDENTIALS = "/Users/christiangrosselfinger/Desktop/Claude code Agents/My first Agent/credentials.json"
TOKEN_OUT    = "/Users/christiangrosselfinger/Desktop/Claude code Agents/My first Agent/token.json"

SCOPES   = "https://mail.google.com/"
REDIRECT = "urn:ietf:wg:oauth:2.0:oob"

with open(CREDENTIALS) as f:
    cfg = json.load(f)["installed"]

CLIENT_ID     = cfg["client_id"]
CLIENT_SECRET = cfg["client_secret"]
TOKEN_URI     = cfg["token_uri"]

def get_url():
    params = {
        "client_id":     CLIENT_ID,
        "redirect_uri":  REDIRECT,
        "response_type": "code",
        "scope":         SCOPES,
        "access_type":   "offline",
        "prompt":        "consent",
    }
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(params)
    print(url)

def exchange(code):
    r = req.post(TOKEN_URI, data={
        "code":          code,
        "client_id":     CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "redirect_uri":  REDIRECT,
        "grant_type":    "authorization_code",
    })
    r.raise_for_status()
    token_data = r.json()

    # Build token.json in the format google-auth expects
    token_json = {
        "token":         token_data.get("access_token"),
        "refresh_token": token_data.get("refresh_token"),
        "token_uri":     TOKEN_URI,
        "client_id":     CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "scopes":        SCOPES.split(),
        "expiry":        None,
    }
    with open(TOKEN_OUT, "w") as f:
        json.dump(token_json, f, indent=2)
    print("Token saved to:", TOKEN_OUT)

    # Confirm which account
    info = req.get(
        "https://www.googleapis.com/oauth2/v2/userinfo",
        headers={"Authorization": f"Bearer {token_data['access_token']}"}
    )
    if info.ok:
        print("Authorized as:", info.json().get("email", "unknown"))

if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else "url"
    if arg == "url":
        get_url()
    else:
        exchange(arg)
