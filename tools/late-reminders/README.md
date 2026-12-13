# Late customers → WhatsApp reminders

`late_reminders.py` reads the «الزبناء» tab of the credit sheet (the
ELECTRO-LMESTOUR credit app), finds the late customers (still owe money and
«الدفعة المقبلة» is before today) and sends each one a reminder on WhatsApp
Web. Every message sent is written at once in `sent_log.csv` (next to the
script): stopping the script (Ctrl+C) and starting it again never sends twice;
whoever got a reminder in the last 7 days is skipped (`--skip-days`).

```bash
pip install -r requirements.txt
python -m playwright install chromium
python late_reminders.py --login-only                         # scan the QR code once
python late_reminders.py --sheet-id <ID> --credentials service_account.json --dry-run
python late_reminders.py --sheet-id <ID> --credentials service_account.json --until 20:00
```

By default it sends in groups (`--batch 10 --delay 30 --pause 180`): about 30 s
between two messages, about 3 minutes of rest after every 10 (both ±15% at
random); 155 messages take about 2 hours. `--batch 0` turns the groups off.

A number that isn't on WhatsApp is skipped at once (no wait, not counted in the
group) and remembered in `sent_log.csv`, so later runs skip it too
(`--retry-no-whatsapp` tries them again). A message that failed for another
reason (chat too slow to open…) is tried again on the next run.

`--until 20:00` (instead of the groups) spreads the messages over the rest of the day: the wait is the
time left divided by the messages left, ±30% at random (155 customers from
9:00 to 20:00 ≈ one message every 3 to 5.5 minutes). The computer must stay on,
awake and online, with the window open, until it ends. Stopped in the middle?
Run the same command again: who already got today's reminder is skipped.

The sheet must be shared with the service account's `client_email`. Instead of
`--sheet-id`, `--xlsx backup.xlsx` reads an Excel backup of the sheet (no Google
key needed; the «الزبناء» tab is used, `--tab` for another), and `--csv file.csv`
reads the tab downloaded as CSV.

Before sending anything, the script shows the list of late customers (name,
number, due date, days late, amount left) and one example message, then asks
«نصيفطو؟»: type «نعم» or `y` to start, anything else stops without sending.
`--yes` skips the question; `--dry-run` only shows the list.

**Or with the web app's `.env`:** put a file named `.env` next to the script with
`GOOGLE_SHEET_ID`, `GOOGLE_SERVICE_ACCOUNT_EMAIL` and `GOOGLE_PRIVATE_KEY` (same
lines as the app). Then neither `--sheet-id` nor a JSON key is needed:
`python late_reminders.py --chrome --dry-run`. Never share or commit this file.

⚠️ Sending many messages a few seconds apart to people who never wrote to the
shop's number can get the number blocked by WhatsApp. For a long list use
`--until`, and try `--max 10` first.

## Using Google Chrome / staying logged in

The QR code is scanned **once**: the login is kept in the folder `.wa-profile`
next to the script, and every later run opens WhatsApp already logged in.
`--chrome` uses the Google Chrome installed on the PC instead of Playwright's
browser (then `python -m playwright install chromium` is not needed).

Your everyday Chrome profiles can't be driven directly (Chrome refuses it), but
the WhatsApp login of one of them can be copied into the script's profile:

```bash
python late_reminders.py --list-chrome-profiles                  # folder | name | email
python late_reminders.py --from-chrome-profile "shop@gmail.com" --login-only
```

`--from-chrome-profile` takes the profile's folder («Profile 3»), its name or
its email. Close Chrome completely before (also the icon near the clock). If
WhatsApp still shows a QR code, scan it once: it is then kept in `.wa-profile`.

## Audio after the text

`--audio-dir audios` (a folder with `1.m4a`, `2.m4a` … `15.m4a`; `.mp3` / `.ogg`
work too) sends, right after each text, the audio of **today's day of the
month**: with 15 files, day 1 → `1.m4a` … day 15 → `15.m4a`, day 16 → `1.m4a`
again, day 31 → `1.m4a`. Everyone gets the same audio on a given day.
`--audio file.m4a` sends one fixed file instead.

The audio arrives as an audio file (play button), not as a voice note recorded
live. If an audio can't be sent, the text still counts as sent (never sent
twice); the list (`sent_log.csv`) says «✓» or «✗» after the file name, and a
screenshot is saved in `logs/` to see what WhatsApp showed.
