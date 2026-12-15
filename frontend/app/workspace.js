"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import LoginForm from "./login/form";
import AccountMenu from "./account-menu";
import Brand from "./brand";
import ApplicationDetails from "./application-details";
import ResumeRecommendations from "./recommend/upload";
import RecommendationResults, { hasMatches } from "./recommend/results";

const statuses = {
  new: "New match", materials_ready: "Materials ready", form_opened: "In review", needs_manual_review: "Needs manual review", submission_unconfirmed: "Submission needs verification",
  applied: "Applied", interview: "Interview", offer: "Offer", rejected: "Rejected", skipped: "Skipped",
};

const views = ["Resume", "Matches", "Automation", "Tracker"];
const roleTabs = [["", "All roles"], ["Internship", "Internships"], ["Early career", "Early career"], ["Other eligible", "Level unclear"]];
const reviewStatuses = ["materials_ready", "needs_manual_review"];
const resettableStatuses = ["new", "materials_ready", "needs_manual_review", "skipped"];
const earlyCareer = title => /\b(intern(?:ship)?|new grad(?:uate)?|graduate trainee|early career|entry level|junior|fresher)\b/i.test(title);

function Preferences({ settings, area, saving, save }) {
  const [fields, setFields] = useState({
    ...settings,
    preferred_locations: settings.preferred_locations.join(", "),
  });
  const update = (key, value) => setFields(previous => ({ ...previous, [key]: value }));
  return <form className="settings" onSubmit={event => {
    event.preventDefault();
    save({ ...fields, preferred_locations: fields.preferred_locations.split(",").map(value => value.trim()).filter(Boolean) });
  }}>
    <label>Preferred locations<input value={fields.preferred_locations} onChange={event => update("preferred_locations", event.target.value)} placeholder={area.source === "resume" ? area.locations.join(", ") + " (from resume)" : "Cities or countries, separated by commas"} /></label>
    <label>Remote work<select value={String(fields.open_to_remote)} onChange={event => update("open_to_remote", JSON.parse(event.target.value))}>
      <option value="null">Use default</option><option value="true">Open to remote</option><option value="false">Exclude remote jobs</option>
    </select></label>
    <label>Compensation expectations<input value={fields.compensation} onChange={event => update("compensation", event.target.value)} /></label>
    <button type="submit" className="primary" disabled={saving}>{saving ? "Saving…" : "Save preferences"}</button>
  </form>;
}

function Badge({ children }) {
  return <span className="badge">{children}</span>;
}

export default function Dashboard({ account, localWorkspace = false }) {
  const workspaceApi = localWorkspace ? "/api/workspace?local=1" : "/api/workspace";
  const [data, setData] = useState(null);
  const [requestedView, setView] = useState("Resume");
  const [lastAnalysis, setLastAnalysis] = useState(null);
  const accountMatches = account && (lastAnalysis?.email === account.email ? lastAnalysis.result : account.profile);
  const matchesAvailable = hasMatches(accountMatches);
  const view = requestedView === "Matches" && !matchesAvailable ? "Resume" : requestedView;
  const automationView = view === "Automation";
  const [showOwnerSettings, setShowOwnerSettings] = useState(false);
  const [query, setQuery] = useState("");
  const [stage, setStage] = useState("all");
  const [sort, setSort] = useState("fit");
  const [freshOnly, setFreshOnly] = useState(false);
  const [role, setRole] = useState("");
  const [company, setCompany] = useState("");
  const [mode, setMode] = useState("");
  const [score, setScore] = useState(null);
  const [batch, setBatch] = useState([]);
  const [showBatchApproval, setShowBatchApproval] = useState(false);
  const [batchApproval, setBatchApproval] = useState("");
  const [showApplicationDetails, setShowApplicationDetails] = useState(false);
  const [handsOffBoards, setHandsOffBoards] = useState([]);
  const [handsOffApproval, setHandsOffApproval] = useState("");
  const [boardSearch, setBoardSearch] = useState("");
  const [companyName, setCompanyName] = useState("");
  const [notice, setNotice] = useState("");
  const [selection, setSelection] = useState("");
  const [applicationMode, setApplicationMode] = useState("manual");
  const [approvedJob, setApprovedJob] = useState("");
  const [error, setError] = useState("");
  const [refreshError, setRefreshError] = useState("");
  const [pending, setPending] = useState("");
  const [saved, setSaved] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const response = await fetch(workspaceApi, { cache: "no-store" });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error);
      setData(result);
      setRefreshError("");
    } catch (err) {
      setRefreshError(err.message || "Could not connect to the workspace.");
    }
  }, [workspaceApi]);

  useEffect(() => { refresh(); }, [refresh]);

  const search = data?.operations?.search;
  const application = data?.operations?.application;
  const automation = data?.operations?.automation;
  const handsOffRunning = automation?.running && automation?.mode === "hands-off";
  const availableBoards = data?.hands_off_boards || [];
  const chosenBoards = availableBoards.filter(board => handsOffBoards.includes(board.key));
  const automationReady = Boolean(data?.candidate);
  const contactSignature = data?.application?.signature;
  const standingApprovalKey = JSON.stringify([data?.resume_sha256, contactSignature, chosenBoards]);
  const running = Boolean(search?.running || application?.running || automation?.running);
  useEffect(() => {
    if (!running && !refreshError) return;
    let stopped = false;
    let timer;
    async function poll() {
      await refresh();
      if (!stopped) timer = setTimeout(poll, 5000);
    }
    timer = setTimeout(poll, 5000);
    return () => { stopped = true; clearTimeout(timer); };
  }, [refresh, running, refreshError]);

  const area = data?.search_area;
  const areaLabel = area?.locations.join(", ") || "Any onsite location";
  const remoteLabel = area?.remote
    ? area.remote_regions.length ? ` · Remote in ${area.remote_regions.join(", ")} or worldwide` : " · Remote where eligible"
    : "";
  const jobs = data?.jobs;
  const eligibleCount = jobs?.filter(job => job.eligible).length || 0;
  const minimum = score ?? data?.settings.match_threshold ?? 45;
  const companyOptions = [...new Set((jobs || []).filter(job => job.eligible).map(job => job.company))].sort();
  const progress = search?.lines?.findLast(line => line.startsWith("Scanned "));
  const ready = (jobs || []).filter(job => job.eligible && reviewStatuses.includes(job.status)).length;
  const trackedCount = jobs?.filter(job => job.tracked).length || 0;

  const filteredJobs = useMemo(() => {
    const term = query.trim().toLowerCase();
    const rows = (jobs || []).filter(job =>
      (view === "Automation" ? job.eligible && (!freshOnly || job.fresh) : job.tracked) &&
      (stage === "all" || job.status === stage || (stage === "review" && reviewStatuses.includes(job.status))) &&
      (view !== "Automation" || ((!company || job.company === company) && (!mode || job.work_mode === mode) &&
          (job.score ?? 0) >= minimum)) &&
      [job.title, job.company, job.location].some(text => text?.toLowerCase().includes(term)));
    if (sort === "company") rows.sort((a, b) => a.company.localeCompare(b.company));
    if (sort === "early") rows.sort((a, b) => Number(earlyCareer(b.title)) - Number(earlyCareer(a.title)) || (b.score ?? 0) - (a.score ?? 0));
    if (sort === "fit") rows.sort((a, b) => (b.score ?? 0) - (a.score ?? 0));
    return rows;
  }, [jobs, view, stage, query, sort, company, mode, minimum, freshOnly]);
  const shown = automationView && role ? filteredJobs.filter(job => job.role_type === role) : filteredJobs;
  const roleLabel = roleTabs.find(([value]) => value === role)?.[1];

  function showAllActiveMatches() {
    setRole("");
    setQuery("");
    setStage("all");
    setFreshOnly(false);
    setCompany("");
    setMode("");
    setScore(0);
  }
  const selected = shown.find(job => job.id === selection) || shown[0];
  const approvalKey = selected ? JSON.stringify([selected.id, selected.company, selected.title]) : "";
  const canOpen = job => job?.eligible && ["new", "materials_ready", "form_opened", "needs_manual_review"].includes(job.status);
  const canAuto = job => job?.auto_submit_available && (!automation?.running || job.status === "materials_ready");
  const selectedBatch = batch.map(id => jobs?.find(job => job.id === id)).filter(canOpen);
  const approvedBatch = selectedBatch.filter(canAuto);
  const postings = approvedBatch.map(job => ({ jobId: job.id, company: job.company, title: job.title }));
  const batchKey = JSON.stringify(postings);
  const activeBatch = (application?.lines || []).findLast(line => /^(?:Applying |Batch complete)/.test(line));

  async function act(action, jobId, status, settings, extra = {}) {
    setError("");
    setNotice("");
    if (["start-hands-off", "approved-auto-batch", "approved-auto-submit", "batch", "apply"].includes(action) && !contactSignature) {
      setShowApplicationDetails(true);
      setView("Automation");
      setNotice("Review and confirm your application details first.");
      return;
    }
    setPending(action);
    try {
      const response = await fetch(workspaceApi, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action, jobId, status, settings, ...extra }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error);
      await refresh();
      if (action === "settings") setSaved(true);
      if (action === "application-details") setShowApplicationDetails(false);
      if (action === "start-hands-off") {
        setHandsOffApproval("");
      }
      if (result.message) setNotice(result.message);
      if (action === "batch" || action === "approved-auto-batch") {
        setBatch([]);
        setBatchApproval("");
        setShowBatchApproval(false);
      }
      if (action === "approved-auto-submit") setApprovedJob("");
    } catch (err) {
      setError(err.message || "The operation failed.");
    } finally {
      setPending("");
    }
  }

  return (
    <div className="shell">
      <header className="navigation workspace-navigation">
        <Brand />
        <nav aria-label="Workspace">
          {views.map(name => (
            <button key={name} className={view === name ? "nav active" : "nav"}
              disabled={name === "Matches" && !matchesAvailable}
              title={name === "Matches" && !matchesAvailable ? "Upload a resume before opening matches" : undefined}
              aria-current={view === name ? "page" : undefined}
              onClick={() => { setView(name); setStage("all"); setQuery(""); setShowOwnerSettings(false); }}>
              {name}
            </button>
          ))}
        </nav>
        <AccountMenu key={account?.email || "signed-out"} account={account} />
      </header>
      <main>
        <header className="top">
          <div>
            <h1>{view === "Resume" ? "Resume profile" : view === "Matches" ? "Job matches" : view === "Tracker" ? "Application tracker" : "Automation"}</h1>
            {data && view === "Automation" && <div className="summary">
              <span>Automation resume · {data.candidate?.name || 'Upload a resume'}</span><span>{eligibleCount} active matches</span><span>{data.companies} career sources</span>
              <button type="button" onClick={() => { setView("Resume"); setShowOwnerSettings(true); }}>{areaLabel}{remoteLabel}</button>
            </div>}
            {data && view === "Tracker" && <p className="summary">{trackedCount} tracked applications</p>}
          </div>
          {automationView && <div className="scan-actions">
            <button className="secondary" disabled={!automationReady || !data?.application} onClick={() => setShowApplicationDetails(previous => !previous)}>
              {contactSignature ? "Application details" : "Set application details"}
            </button>
            <button className="secondary" disabled={!automationReady || search?.running || automation?.running || pending === "search"} onClick={() => act("search")}>
              {search?.running || pending === "search" ? "Searching boards…" : "Scan once"}
            </button>
            <button className="primary" disabled={!automationReady || search?.running || automation?.stopping || pending.startsWith("start-") || pending.startsWith("stop-")}
              onClick={() => act(automation?.running ? "stop-automation" : "start-automation")}>
              {automation?.stopping ? "Stopping…" : automation?.running ? "Stop automation" : "Start automation"}
            </button>
          </div>}
        </header>

        {automationView && data && !automationReady && <div className="automation-queue">
          <p>Upload a PDF and select <strong>Save for automation</strong> to start applying from your account.</p>
          <button className="secondary" onClick={() => setView("Resume")}>Upload resume</button>
        </div>}
        {refreshError && <div role="alert" className="alert">
          {view === "Resume" || view === "Matches"
            ? "Automation workspace could not load. Resume upload and job matches are still available."
            : refreshError} <button onClick={refresh}>Retry workspace</button>
        </div>}
        {error && <div role="alert" className="alert">{error}</div>}
        {notice && <p role="status" className="muted">{notice}</p>}
        {!data && !refreshError && <p role="status">Loading your workspace…</p>}
        {data && <>
          {automationView && showApplicationDetails && data.application && <ApplicationDetails
            key={contactSignature || data.resume_sha256}
            defaults={data.application.defaults} settings={data.settings}
            signature={contactSignature} saving={pending === "application-details"}
            save={details => act("application-details", undefined, undefined, undefined, { details, approved: true })} />}
          {automationView && <section className="panel hands-off-panel" aria-label="Hands-off apply">
            <h2>Hands-off apply</h2>
            <p className="muted">Scans hourly and attempts up to three confirmed early-career matches per session at 90% fit or higher. Only the employers you approve are eligible.</p>
            {handsOffRunning ? <p role="status">Hands-off apply is running.</p> : <>
            {automation?.running ? <p>Use <strong>Stop automation</strong> above to end the current review-only session first.</p>
              : search?.running || application?.running ? <p>Wait for the current search or application session to finish.</p>
              : !automationReady ? <p>Save a resume for automation to enable hands-off apply.</p>
              : !contactSignature ? <p><button className="secondary" onClick={() => setShowApplicationDetails(true)}>Set application details first</button></p>
              : data && data.browser_available === false ? <p>Online auto-apply needs a Render plan with at least 2 GB of memory. Apply with the employer link, or run the app on your computer to let the agent apply.</p>
              : !availableBoards.length ? <p>No supported employers are available for hands-off apply.</p>
              : <>
            <label className="upload-field">Find an employer
              <input value={boardSearch} placeholder="Search supported employers" onChange={event => setBoardSearch(event.target.value)} />
            </label>
            <div className="board-choices" role="group" aria-label="Employers allowed to receive applications">
              {availableBoards.filter(board => board.company.toLowerCase().includes(boardSearch.trim().toLowerCase())).map(board =>
                <label key={board.key}>
                  <input type="checkbox" checked={handsOffBoards.includes(board.key)}
                    disabled={handsOffBoards.length >= 10 && !handsOffBoards.includes(board.key)}
                    onChange={event => setHandsOffBoards(previous => event.target.checked ? [...previous, board.key] : previous.filter(key => key !== board.key))} />
                  {board.company}
                </label>
              )}
            </div>
            {chosenBoards.length > 0 && <p><strong>Selected employers</strong> · {chosenBoards.map(board => board.company).join(", ")}</p>}
            <label className="approval"><input type="checkbox" disabled={!chosenBoards.length}
              checked={chosenBoards.length > 0 && handsOffApproval === standingApprovalKey}
              onChange={event => setHandsOffApproval(event.target.checked ? standingApprovalKey : "")} />
              I authorize automatic submissions using my current resume and contact details to the selected employers during this session.
            </label>
            </>}
            <button className="primary" disabled={!automationReady || !contactSignature || running || !chosenBoards.length || handsOffApproval !== standingApprovalKey || Boolean(pending)}
              onClick={() => act("start-hands-off", undefined, undefined, undefined,
                { boards: chosenBoards, resumeSha256: data.resume_sha256, contactSignature, approved: true })}>Start hands-off apply</button>
            </>}
          </section>}
          {automationView && search?.running && <div className="search-progress" role="status">{progress || "Connecting to company career pages…"}</div>}
          {automationView && application?.running && application.lines.some(line => /^(filled |uploaded )/.test(line)) &&
            <div className="automation-queue" role="status">Review the prefilled form in the separate Chromium window. Complete the remaining fields and close the window when finished.</div>}
          {automationView && (automation?.running || ready > 0) && <div className="automation-queue">
            <div><strong>{handsOffRunning ? "Hands-off apply running" : `${ready} ready for review`}</strong>
              {automation?.running && <p className="muted">{automation.lines.at(-1) || "Starting automation…"}</p>}
            </div>
            <button className="secondary" type="button" onClick={() => {
              showAllActiveMatches();
              setStage("review");
              document.getElementById("job-results")?.scrollIntoView({ block: "start" });
            }}>Review queue</button>
          </div>}
          {automationView && activeBatch && <div className="automation-queue" role="status"><strong>{activeBatch}</strong></div>}
          {automationView && (search || application || automation) && <section className="operations" aria-label="Pipeline activity" aria-live="polite">
            {[["Career search", search], ["Browser review", application], ["Automation log", automation]].filter(([, op]) => op).map(([name, op]) =>
              <details key={name} open={name === "Automation log" ? op.exitCode != null && op.exitCode !== 0 : op.running || op.exitCode !== 0}>
                <summary>{name} <Badge>{op.running ? "Running" : op.exitCode === 0 ? "Finished" : "Needs attention"}</Badge></summary>
                <pre>{op.lines.join("\n") || "Starting…"}</pre>
              </details>)}
          </section>}

          {view === "Tracker" && <p className="tracker-download"><a href={workspaceApi + (localWorkspace ? "&" : "?") + "download=applications"} download>Download applications.csv ↓</a></p>}
        </>}
        {view === "Resume" ? <div className="resume-tab">
            {account ? <ResumeRecommendations key={account.email} embedded account={account} allowAutomation={!localWorkspace}
              onAnalysis={result => { setLastAnalysis({ email: account.email, result }); if (result.savedForAutomation) refresh(); }} onViewMatches={() => setView("Matches")} />
              : <LoginForm embedded />}
            {!matchesAvailable && <p className="muted">Upload a resume to unlock your Matches tab.</p>}
            {data && <details className="panel profile owner-settings" open={showOwnerSettings}
              onToggle={event => setShowOwnerSettings(event.currentTarget.open)}>
              <summary>Automation settings</summary>
              <p className="muted">These preferences apply to the saved resume used by local automation.</p>
            <h3 id="search-preferences">Where would you like to work?</h3>
            {area?.source === "resume" && <p className="muted area-note">The default comes from your resume. Enter your preferred locations to change where the automation searches.</p>}
            <Preferences settings={data.settings} area={area} saving={pending === "settings"} save={settings => {
              setSaved(false);
              act("settings", undefined, undefined, settings);
            }} />
            {localWorkspace && <>
            <h3>Monitor another company</h3>
            <form className="company-add" onSubmit={event => {
              event.preventDefault();
              act("add-company", undefined, undefined, undefined, { company: companyName });
            }}>
              <input aria-label="Company name" placeholder="Company name" value={companyName} onChange={event => setCompanyName(event.target.value)} required />
              <button className="primary" disabled={pending === "add-company"}>Add company</button>
            </form>
            </>}
            {saved && <p className="muted" role="status">Preferences saved. Run a new search to update your matches.</p>}
            </details>}
          </div> : view === "Matches" ?
            <RecommendationResults result={accountMatches} showHeading={false} /> : data && <div className="workspace">
            <section id="job-results" className="panel results" aria-label="Job results">
              {view === "Automation" && <div className="role-tabs" role="group" aria-label="Role type">
                {roleTabs.map(([value, label]) =>
                  <button key={value} aria-pressed={role === value} onClick={() => setRole(value)}>
                    {label} ({value ? filteredJobs.filter(job => job.role_type === value).length : filteredJobs.length})
                  </button>)}
              </div>}
              <div className="filters">
                <input aria-label="Find a job" placeholder="Search company, title, or location" value={query} onChange={event => setQuery(event.target.value)} />
                <select aria-label="Filter by status" value={stage} onChange={event => setStage(event.target.value)}>
                  <option value="all">All statuses</option>
                  {automationView && <option value="review">Review queue</option>}
                  {Object.entries(statuses).filter(([value]) => automationView || !["new", "materials_ready", "skipped"].includes(value)).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                </select>
                <select aria-label="Sort jobs" value={sort} onChange={event => setSort(event.target.value)}>
                  <option value="early">Early career first</option><option value="fit">Best fit</option><option value="company">Company A–Z</option>
                </select>
              </div>
              {view === "Automation" && <details className="filter-drawer"><summary>Filters <span>{minimum}% minimum</span></summary><div className="match-filters">
                <select aria-label="Match recency" value={freshOnly ? "fresh" : "all"} onChange={event => setFreshOnly(event.target.value === "fresh")}>
                  <option value="fresh">New this scan</option><option value="all">All active matches</option>
                </select>
                <select aria-label="Company" value={company} onChange={event => setCompany(event.target.value)}>
                  <option value="">All companies</option>
                  {companyOptions.map(value => <option key={value}>{value}</option>)}
                </select>
                <select aria-label="Work mode" value={mode} onChange={event => setMode(event.target.value)}>
                  <option value="">All work modes</option>
                  {["Remote", "Hybrid", "Onsite", "Unspecified"].map(value => <option key={value}>{value}</option>)}
                </select>
                <label>Minimum match score <strong>{minimum}%</strong>
                  <input aria-label="Minimum match score" type="range" min="0" max="100" value={minimum} onChange={event => setScore(Number(event.target.value))} onPointerUp={() => {
                    if (score != null && minimum !== data.settings.match_threshold) act("settings", undefined, undefined, { ...data.settings, match_threshold: minimum });
                  }} onKeyUp={() => {
                    if (score != null && minimum !== data.settings.match_threshold) act("settings", undefined, undefined, { ...data.settings, match_threshold: minimum });
                  }} />
                </label>
              </div></details>}
              {selectedBatch.length > 0 && <section className="batch-panel" aria-label="Selected applications">
                <div className="batch-toolbar">
                  <strong>{selectedBatch.length} selected</strong>
                  {localWorkspace && <button className="secondary" disabled={handsOffRunning || application?.running || pending === "batch"}
                    onClick={() => act("batch", undefined, undefined, undefined, { jobIds: selectedBatch.map(job => job.id) })}>Review manually</button>}
                  <button className="primary" disabled={handsOffRunning || application?.running || !approvedBatch.length}
                    onClick={() => setShowBatchApproval(value => !value)}>Review batch submission</button>
                </div>
                {selectedBatch.length > approvedBatch.length && <p className="muted">
                  {selectedBatch.length - approvedBatch.length} selected need manual review or background preparation.
                </p>}
                {showBatchApproval && approvedBatch.length > 0 && <div className="batch-confirm">
                  <ul>{approvedBatch.map(job => <li key={job.id}><strong>{job.company}</strong> · {job.title}</li>)}</ul>
                  <label className="approval"><input type="checkbox" checked={batchApproval === batchKey}
                    onChange={event => setBatchApproval(event.target.checked ? batchKey : "")} />
                    I authorize sending my resume and contact details to these employers for the listed jobs.
                  </label>
                  <button className="primary" disabled={batchApproval !== batchKey || handsOffRunning || application?.running || pending === "approved-auto-batch"}
                    onClick={() => act("approved-auto-batch", undefined, undefined, undefined, { postings, approved: true })}>
                    Submit {approvedBatch.length} approved {approvedBatch.length === 1 ? "application" : "applications"}
                  </button>
                </div>}
              </section>}
              <div className="queue-label">
                {shown.length} {shown.length === 1 ? "opening" : "openings"} across {new Set(shown.map(job => job.company)).size} employers
                {automationView && shown.length !== eligibleCount && ` · ${eligibleCount} active matches total`}
              </div>
              {shown.length ? <ul className="queue">{shown.map(job => <li key={job.id}>
                {canOpen(job) && <input className="batch-check" type="checkbox" aria-label={`Select ${job.title} at ${job.company} for batch`}
                  checked={batch.includes(job.id)} disabled={batch.length >= 10 && !batch.includes(job.id)}
                  onChange={event => setBatch(current => event.target.checked ? [...current, job.id] : current.filter(id => id !== job.id))} />}
                <button className={selected?.id === job.id ? "job selected" : "job"} onClick={() => {
                  setSelection(job.id);
                  if (window.matchMedia("(max-width: 760px)").matches) {
                    document.getElementById("job-detail")?.scrollIntoView({ block: "start", behavior: "smooth" });
                  }
                }} aria-pressed={selected?.id === job.id}>
                  <span className="company-icon">{job.company?.slice(0, 2).toUpperCase()}</span>
                  <span className="job-copy"><strong>{job.title}</strong>{job.fresh && <span className="badge fresh-badge">New</span>}<small>{job.company}{job.location && ` · ${job.location}`}</small></span>
                  <span className="score">{job.score == null ? "—" : `${job.score}%`}</span>
                </button>
              </li>)}</ul> : <div className="empty">
                <strong>{automationView ? "No matches in this view" : "No tracked applications in this view"}</strong>
                {automationView && eligibleCount > 0 ? <>
                  <p>{role && filteredJobs.length ? `No openings under “${roleLabel}” with your current filters.` : "Your current filters hide all active matches."}</p>
                  {role && filteredJobs.length > 0
                    ? <button className="secondary" onClick={() => setRole("")}>Show all roles ({filteredJobs.length})</button>
                    : <button className="secondary" onClick={showAllActiveMatches}>Show all active matches ({eligibleCount})</button>}
                </> : automationView && automationReady && !localWorkspace ? <>
                  <p>{search?.running ? "Checking openings against your saved automation resume…" : "Load previously scanned openings and score them against your saved automation resume, or use Scan once to check career pages."}</p>
                  <button className="secondary" disabled={running || Boolean(pending)} onClick={() => act("catalog-matches")}>Load catalog matches</button>
                  {!search?.running && search?.exitCode !== 0 && search?.exitCode != null && <p role="alert">Could not finish checking openings. Try again.</p>}
                </> : <p>{automationView ? (automationReady ? "Scan career pages for openings in your search area." : "Save your resume for automation to find openings.") : query.trim() || stage !== "all" ? "Try a different filter." : "Opened or submitted applications appear here."}</p>}
              </div>}
            </section>

            <section id="job-detail" className="panel detail" aria-label="Selected job">
              {selected ? <>
                <div className="detail-meta"><span className="employer">{selected.company}</span><Badge>{statuses[selected.status] || selected.status}</Badge></div>
                <h2>{selected.title}</h2>
                <p className="muted job-location">{selected.location || "Location unspecified"} · {selected.work_mode}</p>
                <p className="level-note">{selected.role_type === "Other eligible" ? "Seniority not confirmed by the posting" : selected.role_type}</p>
                <div className="application-options">
                  <fieldset>
                    <legend>Application mode</legend>
                    <label><input type="radio" name="application-mode" checked={applicationMode === "manual"}
                      onChange={() => { setApplicationMode("manual"); setApprovedJob(""); }} /> Manual review</label>
                    <label><input type="radio" name="application-mode" checked={applicationMode === "auto"}
                      onChange={() => { setApplicationMode("auto"); setApprovedJob(""); }} /> Approved auto-submit</label>
                  </fieldset>
                  {applicationMode === "auto" && (selected.auto_submit_available ? <>
                    <label className="approval"><input type="checkbox" checked={approvedJob === approvalKey}
                      onChange={event => setApprovedJob(event.target.checked ? approvalKey : "")} />
                      I authorize sending my resume and contact details to {selected.company} for this posting.
                    </label>
                    {automation?.running && selected.status !== "materials_ready" && <p className="muted">Wait for background preparation to finish this resume.</p>}
                  </> : data.browser_available === false ? <p className="muted">Online auto-apply needs a Render plan with at least 2 GB of memory. Apply with the employer link, or run the app on your computer to let the agent apply.</p> : <p className="muted">This posting needs manual review. Auto-submit requires a supported form, a fit score of at least 85%, and no recorded skill gaps.</p>)}
                  <div className="job-primary">
                    {applicationMode === "manual" ? (data.desktop_prefill ?
                      <button className="primary" disabled={!canOpen(selected) || application?.running || pending === "apply"}
                        onClick={() => act("apply", selected.id)}>
                        {application?.running || pending === "apply" ? "Review in progress" : handsOffRunning ? "Stop automation & prefill" : "Open & prefill"}
                      </button> : null) :
                      <button className="primary" disabled={!canAuto(selected) || approvedJob !== approvalKey ||
                        handsOffRunning || application?.running || pending === "approved-auto-submit"}
                        onClick={() => act("approved-auto-submit", selected.id, undefined, undefined,
                          { approved: true, company: selected.company, title: selected.title })}>Submit approved application</button>}
                    {/^https?:\/\//i.test(selected.url || "") && <a href={selected.url} target="_blank" rel="noreferrer">{!data.desktop_prefill && applicationMode === "manual" ? "Apply on employer site ↗" : "View posting ↗"}</a>}
                  </div>
                  {applicationMode === "manual" && data.desktop_prefill && handsOffRunning && application?.running &&
                    <p role="status">Waiting for hands-off automation to stop. The review window opens when it finishes.</p>}
                </div>
                {selected.application_note && <p className="level-note">{selected.application_note}</p>}
                <div className="fit"><div><strong>Resume fit</strong><span>{selected.score ?? "—"}{selected.score == null ? "" : "%"}</span></div><progress max="100" value={selected.score ?? 0} aria-label="Resume fit" /><p>{selected.reason || "No score available."}</p></div>
                <h3>Matched evidence</h3><div className="tags">{selected.matched.length ? selected.matched.map(skill => <Badge key={skill}>{skill}</Badge>) : <span className="muted">No matched skills recorded</span>}</div>
                {selected.projects.length > 0 && <><h3>Relevant projects</h3><div className="tags">{selected.projects.map(project => <Badge key={project}>{project}</Badge>)}</div></>}
                {selected.missing.length > 0 && <><h3>Skill gaps to review</h3><div className="tags gaps">{selected.missing.map(skill => <Badge key={skill}>{skill}</Badge>)}</div></>}
                <div className="actions">
                  {["form_opened", "submission_unconfirmed"].includes(selected.status) && <button type="button" className="secondary"
                    disabled={pending === "status"} onClick={() => act("status", selected.id, "applied")}>I submitted this application</button>}
                  <label>Status<select value={selected.status} disabled={pending === "status"} onChange={event => act("status", selected.id, event.target.value)}>
                    {(!["new", "applied", "interview", "offer", "rejected", "skipped"].includes(selected.status)) && <option value={selected.status}>{statuses[selected.status]}</option>}
                    {["new", "applied", "interview", "offer", "rejected", "skipped"]
                      .filter(value => value === selected.status || (
                        (value !== "new" || selected.eligible) &&
                        (!["new", "skipped"].includes(value) || resettableStatuses.includes(selected.status))
                      ))
                      .map(value => <option key={value} value={value}>{statuses[value]}</option>)}
                  </select></label>
                </div>
              </> : <div className="empty">Select an opening to see its resume fit and review actions.</div>}
            </section>
          </div>}
      </main>
    </div>
  );
}
