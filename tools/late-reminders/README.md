# Late customers → WhatsApp reminders

`late_reminders.py` reads the «الزبناء» tab of the credit sheet (the
ELECTRO-LMESTOUR credit app), finds the late customers (still owe money and
«الدفعة المقبلة» is before today) and sends each one a reminder on WhatsApp
Web, one message every 2 seconds (`--delay`), or spread until a time of day (`--until`). A customer gets at most one
reminder per day (`sent_log.csv`).

```bash
pip install -r requirements.txt
python -m playwright install chromium
python late_reminders.py --login-only                         # scan the QR code once
python late_reminders.py --sheet-id <ID> --credentials service_account.json --dry-run
python late_reminders.py --sheet-id <ID> --credentials service_account.json --until 20:00
```

`--until 20:00` spreads the messages over the rest of the day: the wait is the
time left divided by the messages left, ±30% at random (155 customers from
9:00 to 20:00 ≈ one message every 3 to 5.5 minutes). The computer must stay on,
awake and online, with the window open, until it ends. Stopped in the middle?
Run the same command again: who already got today's reminder is skipped.

The sheet must be shared with the service account's `client_email`. Instead of
`--sheet-id`, `--csv file.csv` reads the tab downloaded as CSV.

⚠️ Sending many messages a few seconds apart to people who never wrote to the
shop's number can get the number blocked by WhatsApp. For a long list use
`--until`, and try `--max 10` first.

## Using Google Chrome / staying logged in

The QR code is scanned **once**: the login is kept in the folder `.wa-profile`
next to the script, and every later run opens WhatsApp already logged in.
`--chrome` uses the Google Chrome installed on the PC instead of Playwright's
browser (then `python -m playwright install chromium` is not needed).

Your everyday Chrome profile can't be used directly: Chrome refuses to be
driven by a script on its own default profile, and a profile can't be open in
two windows at once. Use the script's own profile and scan the QR once.
