# Project Context

This is the Reply Agent for Christian Grosselfinger's venue booking campaign.
It works alongside the main agent in the "My first Agent" folder.

Its job is to:
- Read incoming replies to booking emails sent from info@christiangrosselfinger.com
- Classify each reply using Claude
- Auto-reply to simple cases (rejections, basic questions)
- Flag complex replies (booking interest, fee questions, date negotiations) for Christian
- Update the venue CSVs in the My first Agent folder
- Send Christian a daily summary of what was handled and what needs his attention

# About Christian

Christian Grosselfinger is a musician (cello, guitar, keyboard) with 3 concert shows:
- **Cello Storm** — rock/metal/classical fusion, live cello/guitar/keyboard with Virtual Sounds (VS) and live looping
- **Epic Scores Live** — film and video game soundtracks, one-man-orchestra with VS and live looping
- **Romantic Cello** — emotional solo cello with Virtual Sounds (VS), ~90 minutes

He is touring Europe Jan 20 – Mar 26, 2027 by motorhome. Solo performer.
Booking contact: info@christiangrosselfinger.com
Phone/WhatsApp: +39 324 6097709 (https://wa.me/393246097709 )
Website: https://www.christiangrosselfinger.com
Instagram: https://instagram.com/iamchrisgrosselfinger

# Key Paths (My first Agent folder)

All venue data and credentials live in the sibling folder "My first Agent":
- Main venue file: ../My first Agent/output/venues_organised.csv
- Leg files: ../My first Agent/output/tour_2027/
- Artist profile: ../My first Agent/resources/artist_profile.md
- Email log: ../My first Agent/output/email_log.csv
- Google credentials: ../My first Agent/credentials.json
- Gmail token: ../My first Agent/token.json
- Python venv: ../My first Agent/venv/

# Classification Rules

**Auto-reply (handle automatically):**
- Rejection — venue says they can't host / not interested / no availability
- Basic questions: name, show duration, instruments, technical rider, what the show is about

**Flag for Christian (never auto-reply):**
- Any expression of interest in booking
- Fee / payment questions
- Specific date proposals
- Contract or legal questions
- Anything ambiguous or unclear

# Auto-reply Templates

**Rejection** (adapt to email language):
"Thank you for getting back to me — no worries at all. I'll keep [venue name] in mind for future tours. Wishing you a great season ahead!"

**Basic questions:** answer from the artist profile at ../My first Agent/resources/artist_profile.md

# Status Values for CSV Updates

- Rejection → Declined
- Booking interest → Interested — action needed
- Auto-replied question → Replied
- Flagged for Christian → Flag for Christian

# Voice Mode

Christian uses this agent hands-free via voice dictation. Recognise these commands immediately and run the corresponding shell command without asking for confirmation:

- **"voice on"** → run `voice on` in the terminal (creates ~/.voice_mode flag, enables spoken replies)
- **"voice off"** → run `voice off` in the terminal (removes ~/.voice_mode flag, silences spoken replies)
- **"voice status"** → run `voice status` in the terminal (reports whether voice is currently on or off)

After running `voice on`, always use `say` to read your next reply aloud so Christian can confirm it's working.
After running `voice off`, do not call `say` anymore until voice is turned back on.

# Rules

- Always ask clarifying questions before starting a complex task
- Show your plan and steps before executing
- Keep reports and summaries concise — bullet points over paragraphs
- Save all output files to the output/ folder
- Never auto-reply to anything involving money, dates, or contracts
- When in doubt about a reply, flag it for Christian — do not auto-reply
- Daily summary goes to chriskomposer@gmail.com
