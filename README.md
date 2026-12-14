# Job Application Automation

The pipeline reads the current resume before running. It uses resume evidence to select role families, compare job requirements, reorder project bullets, and draft application answers. Playwright fills supported fields and stops for review. Submit manually in the browser. Listings that require a Youth4work account link directly to that application portal.

## Dashboard

Run `./start.sh` and open [Job Search](http://localhost:3000) and sign in. Click **Scan once** to search eligible listings across employer boards and a public India internship feed. Results default to **All active matches** at a 45% cutoff, sorted by fit. **New this scan** shows only first-time matches. The dashboard and Playwright browser run on the same computer.

## Run

```sh
.venv/bin/python run.py search
.venv/bin/python run.py automate
.venv/bin/python run.py watch 60
```

`search` refreshes matches and writes `data/report.md`. `automate` selects the highest-scoring eligible job still marked new and opens it for review. `watch 60` refreshes listings hourly while the command is running. Chromium is required for browser discovery, PDF rendering, and application filling.

```sh
.venv/bin/python run.py profile data/resume.pdf
.venv/bin/python run.py tailor JOB_ID
.venv/bin/python run.py apply JOB_ID
.venv/bin/python run.py status JOB_ID applied
```

You can select up to ten dashboard matches for sequential review or run `.venv/bin/python run.py batch JOB_ID JOB_ID`. The tracker records an observed successful manual submission. If a portal hides the confirmation, use **I submitted this application**.

In the interactive review, enter `edit` to keep editing in the browser, `n` to close it, or `y` when ready to submit manually. The status command records a submission after you make it.

## Configuration and results

- `data/candidate_profile.json` is rebuilt when the resume changes.
- `data/config.json` stores locations, remote preference, work authorization, start date, compensation, and the minimum score. With no location preference set, the dashboard uses the country it can identify from the resume. For the current resume, that means onsite and hybrid roles in India and remote roles that list India or worldwide eligibility. Unanswered application fields require review.
- `data/companies.json` was seeded from `companies.yaml` and is the active company list. Use a JSON list of entries such as `{"name":"Example","url":"https://example.com/careers"}` or use the `name`, `ats`, and `slug` format for a public Greenhouse, Lever, or Ashby feed.
- `data/jobs.db` stores discovered jobs and scores. `data/applications.csv` exports their current state.
- `data/applications/` contains tailored PDFs and evidence-based answers. Tailored PDFs use a serif, single-column Letter layout based on the resume and are checked for a one-page render before upload.

## Career board maintenance

Use `.venv/bin/python -m jobbot.discover_boards --verify data/board_verification.json` to check the catalog. Use `.venv/bin/python -m jobbot.discover_boards 'Company Name'` to try adding an employer by name. Recently unreachable boards are skipped. Career portals that require CAPTCHA, sign-in, or unsupported widgets may need manual review.

Workday tenants use the public Candidate Experience JSON endpoint and published India facets. The crawler uses standard Playwright browser sessions, DOM and network waits for other public portals. The latest scan writes per-source counts to `data/scan_sources.json`.

## Visitor resume uploads

Open the workspace **Resume** tab or use [Visitor sign-in](http://localhost:3000). Visitors sign in or create an account before uploading a resume. The visitor page accepts unlocked, text-based PDFs up to 5 MB and eight pages, then ranks postings from the shared scanned catalog. Visitors can optionally enter a target job title or country. Detected states and cities are promoted to their country for visitor search when the country can be identified. Title matches with insufficient scoring evidence appear under **Related postings**, with the reason shown on each card. It does not alter the owner profile, search settings, or application tracker. Uploaded PDFs are discarded after analysis unless the user explicitly chooses **Save for automation**. The signed-in account retains its own extracted name, graduation, skills, and suggested roles. The workspace starts on **Resume**, enables personal **Matches** after a successful upload, and shows which file produced them. Recent recommendations are saved with the account. They can be refreshed by another upload. The **Automation** tab uses only the signed-in account’s saved automation resume.

The homepage shows visitor sign-in and then resume results at the same URL. Each account gets its own Resume, Matches, Automation, and Tracker tabs. For automation, the account can explicitly retain its uploaded PDF. The original single-user workspace can be enabled separately on loopback by setting `JOBBOT_LOCAL_WORKSPACE=1` before launch and opening `/local-workspace`. Accounts and sessions are stored in a separate SQLite file. This local account flow uses email and password and does not send verification or password-reset emails. For a public deployment, leave `JOBBOT_LOCAL_WORKSPACE` unset and run Next.js with the Python environment and job catalog available on the server. `./start.sh` starts the website locally.

## Deploy on Render

Create a Web Service from this repository with the Docker runtime and leave Root Directory and Docker Command blank. Use a paid instance with a persistent disk mounted at `/app/data`. Configure the health check path as `/`. The container uses Render's `PORT` automatically.

For durable sign-in on a Free web service, create a Neon PostgreSQL project and add its pooled connection string as `JOBBOT_ACCOUNTS_DATABASE_URL` under the Render service's **Environment** settings. Keep the SSL settings from Neon's connection string. The app creates the account tables on first use. This stores accounts, sessions and extracted resume summaries in Neon. Local SQLite accounts are separate. A hosted account lost before configuring Neon needs to be registered again unless you have a backup.

The Free service still uses ephemeral storage for uploaded automation PDFs, the shared job catalog and application tracking. Neon account storage alone does not preserve those files.

The Docker service loads public ATS listings in the background when it starts with an empty catalog. Watch the service logs for `Catalog seed finished`, then upload a resume to match against the new listings. On plans with Render Shell you can also run `cd /app && .venv/bin/python -m jobbot.seed_catalog` manually. Back up any persistent disk and keep this service on one instance while it uses SQLite. Local accounts, resumes, and browser sessions are excluded from the container.

Use the employer posting link for manual review on the hosted dashboard. The visible Playwright review window is available from the local launcher.

## Continuous automation

In the local workspace, **Start automation** scans career pages every hour and prepares up to five application PDFs locally for review. For internship and new-grad profiles, this queue uses postings with explicit early-career wording or an explicitly low experience requirement. **Review queue** opens the prepared applications in Tracker. Visitor mode does not expose these controls.

Use **Stop automation** to stop future scans and preparation. Keep the local server running for background scans. Opening a prepared employer form and submitting it remain separate manual actions. The same supervised scan-and-prepare workflow can run from the terminal with `.venv/bin/python run.py continuous`.

### Application modes

**Manual review** opens and prefills a role so you can submit it in the employer’s browser form. **Approved auto-submit** requires approval for the exact named employer and posting or for a batch of up to ten named postings. It is available for supported Greenhouse, Lever and Ashby URLs when the fit is at least 85% and the current assessment has no gaps. It stops on CAPTCHA, unanswered fields, or an ambiguous form. If submission starts and the site does not confirm success, the tracker records **Submission needs verification** and the automation does not retry.

To apply to several jobs, select them in **Matches** or **Tracker**, open **Review batch submission**, check the employer and role list, and approve it once. The app attempts the approved forms sequentially and records confirmed, review-required, and unconfirmed outcomes. Forms that need a custom answer can be opened manually from the tracker.

### Hands-off sessions

Choose **Set up hands-off apply**, select the employer boards, and authorize your current resume for the session. The worker scans hourly and attempts up to three applications per session at the approved boards, with a minimum 90% fit score. Unapproved employers, unsupported forms, CAPTCHA, missing answers, and previously sent or unconfirmed submissions do not proceed to submission. The authorization ends when the session stops or the resume changes. Manual review and one-off batch approval remain available outside a running hands-off session.

Before prefill or submission, confirm employer-facing details under **Automation → Set application details**. The application email is independent of the visitor login email. A changed automation resume requires fresh confirmation. **Tracker** and its CSV contain application activity only. Prepared PDFs are listed in **Review queue**.
