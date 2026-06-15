# /process-replies

Read Gmail inbox for replies to the venue booking campaign, classify them,
auto-reply where appropriate, update CSVs, and send Christian a daily summary.

## Steps to follow

### 1. Run the reply processor
```bash
cd "/Users/christiangrosselfinger/Desktop/Claude code Agents/My first Agent" && \
source venv/bin/activate && \
python "/Users/christiangrosselfinger/Desktop/Claude code Agents/Reply Agent/Scripts/read_replies.py"
```

### 2. Classification rules

**Auto-reply automatically:**
- Rejection — venue gives a hard, permanent decline (not interested, closing, never hosts concerts). **Not for wrong genre** — that's WRONG_SHOW, which offers the other shows.
- Capacity full — venue says they are fully booked / no capacity right now → use CAPACITY_FULL template (see §3)
- Basic questions: name, show duration, instruments, technical rider, what the show is about

**Flag for Christian — never auto-reply:**
- Any interest in booking
- Fee or payment questions
- Specific date proposals
- Contract or legal questions
- Anything ambiguous or unclear

### 3. Auto-reply tone and language
- **Always reply in the exact language the venue used** — if they wrote in Italian, reply in Italian; German → German; English → English. Never switch languages.
- Use formal address (Sie in German, Lei in Italian, vous in French)
- Keep it warm and brief

**Rejection reply** (hard decline — permanent):
"Thank you for getting back to me — no worries at all. I'll keep [venue name]
in mind for future tours. Wishing you a great season ahead!"

**Capacity full reply** (fully booked / no capacity right now):
"Thank you for your reply. May I ask — are you fully booked for the foreseeable future, or is there a period when capacity might open up? I'm asking because I'll be touring again in 2027 and would love to explore whether we could make something work then.
If you'd prefer not to be contacted again, just let me know and I'll remove you from my list."
(Adapt to the email language. Update CSV status → `Follow up 2027`.)

**Basic questions:**
Answer using the artist profile at:
../My first Agent/resources/artist_profile.md

**Venue asking for upfront payment / donation / rental fee above €300 or £300:**
Auto-reply with this message (adapted to the email language):

"Thank you so much for your detailed response and for being open to hosting a performance — I truly appreciate it.

I want to be transparent: as an independent solo artist, I'm not in a position to invest [amount] upfront without any guarantee of return. I hope you understand — it's not a question of willingness, but of the financial reality of touring independently.

I'd love to find a solution that works for both of us. Would you be open to a ticket split instead? We could agree on a percentage of the ticket revenue shared between us, so both sides benefit from a successful evening and neither takes on all the risk.

I'm genuinely excited about performing at [venue name] and I hope we can find a way to make it work."

Update CSV status → Flag for Christian (so he can follow up if they respond positively).

### 4. CSV updates
Update LEAD_STATUS and VENUE_REPLY in both:
- ../My first Agent/output/venues_organised.csv
- The relevant leg file in ../My first Agent/output/tour_2027/

Status values:
- Rejection → Declined
- Capacity full → Follow up 2027
- Booking interest → Interested — action needed
- Auto-replied question → Replied
- Flagged → Flag for Christian

### 5. Preview before sending

Before sending ANY email (auto-reply, ticket-split proposal, wrong-show reply, or anything else):
- Show the full draft to Christian in the conversation
- Wait for his explicit approval ("yes", "send it", "looks good", etc.)
- Only send after he confirms
- If he asks for changes, edit and show the draft again before sending

Exception: do NOT wait for approval on the daily summary email to chriskomposer@gmail.com.

### 6. Wrong show — show doesn't fit venue

If a venue says the show proposed doesn't fit their concept, style, audience, or programming — in ANY form, e.g.:
- "doesn't fit our concept" / "passt nicht in unser Konzept"
- "not our genre" / "too loud/heavy for us"
- "our audience prefers classical/jazz/etc"
- "ne correspond pas à notre programmation" / "non si adatta al nostro pubblico"
- Venue suggests a different venue instead of booking

The classifier tags these as **WRONG_SHOW** (not REJECTION). The script:
1. Detects which show was sent from the email log
2. Updates CSV: `NOTES` = "Show '[rejected show]' flagged as wrong fit. Try: [other 2 shows] next tour."
3. Updates CSV: `SUGGEST_FOR` = the other 2 shows (so next tour's booking agent pitches the right show)
4. Flags for Christian — never auto-replies

If a venue says their audience is not suitable for the show Christian proposed:
- Apologise briefly — say we must have misread something on their website
- Explain the other 2 shows (not the one already proposed) using the artist profile
- Include 2 video links for each show:
  - Cello Storm: https://youtu.be/LubgfOniNfw and https://youtu.be/T9jv-_f3L9s
  - Epic Scores Live: https://youtu.be/pfcqdkxIeLo and https://youtu.be/U5JLEkP0eV8
  - Romantic Cello: https://www.instagram.com/reels/DAf6PYVtNz7/ and https://www.instagram.com/reels/C_57gq0NDYt/
- Ask if either would be more appropriate for their audience
- Always reply in the same language the venue used

### 7. Bounced emails — spell check and online lookup

When an email bounces (delivery failure):
1. Check if the address looks like a typo (wrong domain, wrong language, obvious misspelling)
2. Search online for the venue's real contact email
3. Compare what we have vs what was found:
   - If the address matches → note it and flag for Christian (venue may have a dead mailbox)
   - If a better address is found → present it to Christian before updating and re-sending
4. Never automatically update and re-send a bounced email without Christian's approval

### 8. Daily summary email
Send to chriskomposer@gmail.com with:
- Total replies processed
- List of auto-replied venues (rejection or question) with one-line summary
- List of venues needing Christian's attention with the full reply text

Do NOT send the summary until all replies have been processed.
