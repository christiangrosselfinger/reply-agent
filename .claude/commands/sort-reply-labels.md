# /sort-reply-labels

Sort emails already sitting in the Gmail **Reply Agent** label into sub-labels
based on each venue's LEAD_STATUS in the CSV files.

## Sub-label mapping

| LEAD_STATUS in CSV              | Sub-label                  |
|---------------------------------|----------------------------|
| Declined                        | Reply Agent/Declined       |
| Replied                         | Reply Agent/Auto-replied   |
| Flag for Christian              | Reply Agent/Flagged        |
| Interested — action needed      | Reply Agent/Flagged        |
| Follow up 2027                  | Reply Agent/Follow up 2027 |
| Wrong Show                      | Reply Agent/Wrong Show     |
| Invalid email                   | Reply Agent/Bounced        |
| (anything else / not in CSV)    | Reply Agent/Other          |

Sub-labels are created automatically if they don't exist yet.
Emails already in a sub-label are skipped (never double-moved).

## Steps to follow

### 1. Run the sorter
```bash
cd "/Users/christiangrosselfinger/Desktop/Claude code Agents/My first Agent" && \
source venv/bin/activate && \
python "/Users/christiangrosselfinger/Desktop/Claude code Agents/Reply Agent/Scripts/sort_labels.py"
```

### 2. Report results
Show Christian a brief summary:
- How many emails were sorted and into which sub-labels
- Any emails that landed in "Other" (sender not found in CSV) — list them so Christian can decide what to do

### 3. Notes
- Never move emails out of a sub-label they're already in
- If the script errors, show the full traceback and diagnose before retrying
