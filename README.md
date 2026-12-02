# Marquee (local + Cloudflare tunnel, SQLite)

## Run
1. Unzip, open PowerShell in the folder.
2. `Set-ExecutionPolicy -Scope Process Bypass` then `.\start.ps1`
3. It installs cloudflared (winget) if missing, starts the server, and prints + copies a public `https://....trycloudflare.com` URL.
4. First-run logins are in `data\initial_credentials.txt` (random passwords; admin = vijaypavan@marquee.com). Change them, then delete the file.

Needs Python 3.9+ (`winget install Python.Python.3.12`). No pip packages.

## Notes
- The URL changes every run (free quick tunnel) and works only while your PC and the script are running. For a stable URL use a named tunnel with your own domain.
- `data/` = SQLite DB (`data/database/marquee.db`), uploads, backups. `source_code/` is safe to replace on updates. Back up by copying `data/` while the server is stopped.
- Admin sees all students; student rows get tutor_id=1 (admin). Chat uses 3-second polling.
- Not built yet: LLM feedback (ai_comment column reserved), analytics, announcements, question bank, interview prep, placement tracker, groups beyond the single group chat.
