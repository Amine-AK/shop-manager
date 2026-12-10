# Late customers → WhatsApp reminders

`late_reminders.py` reads the «الزبناء» tab of the credit sheet (the
ELECTRO-LMESTOUR credit app), finds the late customers (still owe money and
«الدفعة المقبلة» is before today) and sends each one a reminder on WhatsApp
Web, one message every 2 seconds (`--delay`). A customer gets at most one
reminder per day (`sent_log.csv`).

```bash
pip install -r requirements.txt
python -m playwright install chromium
python late_reminders.py --login-only                         # scan the QR code once
python late_reminders.py --sheet-id <ID> --credentials service_account.json --dry-run
python late_reminders.py --sheet-id <ID> --credentials service_account.json
```

The sheet must be shared with the service account's `client_email`. Instead of
`--sheet-id`, `--csv file.csv` reads the tab downloaded as CSV.

⚠️ Sending many messages a few seconds apart to people who never wrote to the
shop's number can get the number blocked by WhatsApp. Start with `--max 10`,
or raise `--delay` (e.g. 30–60) if the list is long.
