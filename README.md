# AICA Pune Batch Alert (Level-1 and Level-2)

This watcher emails a list of CAs when ICAI lists a **Pune** batch of the AICA Level-1 or Level-2 certificate course.

| Item | Detail |
|---|---|
| Pages watched | https://ai.icai.org/aica.php (Level-1) and https://ai.icai.org/aica_level2.php (Level-2) |
| Check frequency | Every 30 minutes. GitHub can delay scheduled runs by a few minutes |
| Alerts to the list | A new Pune batch is listed, or a closed Pune batch reopens |
| Alerts to admin only | A daily heartbeat at about 09:05 IST, a notice when the watcher starts, and a warning if an ICAI page can't be read (at most one every 12 hours) |
| Venue rule | Matches "Pune". Pimpri / Chinchwad / PCMC are excluded. Edit `CITY_KEYWORDS` and `EXCLUDE_KEYWORDS` in the workflow file to change this |
| Privacy | Recipients are BCC'd, and the email list is kept in a GitHub secret, never in the code |
| Cost | Free on a public repository |
| Validity | Runs until 20 Dec 2027, then emails a closing notice and switches itself off |

## One-time setup (about 15 minutes)

**1. Create an app password for aaditya@turtletrailwealth.com**
- Google Account → Security → turn on 2-Step Verification if it is off.
- Go to https://myaccount.google.com/apppasswords and create one named "AICA watcher". Copy the 16-character password.
- If the option is missing, your Google Workspace admin has to allow app passwords.

**2. Create the repository**
- Sign in to GitHub as **chhajedaaditya** → New repository → name `aica-pune-alert` → **Public** → Create.
- Upload all files from this folder, including the hidden `.github/workflows/aica-watch.yml`. Keep the folder structure exactly as it is.

**3. Add secrets** (Repository → Settings → Secrets and variables → Actions → New repository secret)

| Secret name | Value |
|---|---|
| `SMTP_USER` | aaditya@turtletrailwealth.com |
| `SMTP_APP_PASSWORD` | the 16-character app password from step 1 |
| `RECIPIENTS` | krj@financesquare.in (add more addresses separated by commas) |
| `ADMIN_EMAIL` | aaditya@turtletrailwealth.com |

**4. Run it once**
- Actions tab → enable workflows if GitHub asks → "AICA Pune batch watcher" → **Run workflow**.
- Within a minute you should get a "watcher started (baseline)" email and a heartbeat at aaditya@turtletrailwealth.com.

## Day-to-day
- **Add or remove a friend:** edit the `RECIPIENTS` secret.
- **Pause:** Actions → the workflow → "…" → Disable workflow.
- **Check health:** the daily heartbeat email. If it stops arriving, open the Actions tab and look at the latest run.

## Notes
- "Open/Closed" is read from the "Registration Closed" stamp on each batch banner. Recipients should always confirm on the ICAI site.
- GitHub disables scheduled workflows in public repos after 60 days without repository activity. The daily heartbeat commits `state.json`, which counts as activity, so this should not happen.
- This is an informal, non-commercial alert for CA friends. It is not affiliated with ICAI.
