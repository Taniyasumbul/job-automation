"use client";

import { useRef, useState } from "react";
import { useRouter } from "next/navigation";
import AccountMenu from "../account-menu";
import RecommendationResults, { hasMatches } from "./results";

export default function ResumeRecommendations({ embedded = false, account, onAnalysis, onViewMatches, allowAutomation = false }) {
  const router = useRouter();
  const Container = embedded ? "section" : "main";
  const [file, setFile] = useState(null);
  const [result, setResult] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const fields = useRef(null);

  async function analyze(event) {
    event.preventDefault();
    setError("");
    setResult(null);
    if (!file || file.size > 5 * 1024 * 1024) {
      setError("Choose a PDF resume up to 5 MB.");
      return;
    }
    setBusy(true);
    try {
      const response = await fetch("/api/recommend", { method: "POST", body: new FormData(fields.current) });
      if (response.status === 401) {
        if (embedded) router.refresh();
        else window.location.replace("/");
        return;
      }
      const suggestions = await response.json();
      if (!response.ok) throw new Error(suggestions.error);
      setResult(suggestions);
      onAnalysis?.(suggestions);
      if (suggestions.profileSaved) router.refresh();
    } catch (err) {
      setError(err.message || "Could not analyze the resume.");
    } finally {
      setBusy(false);
    }
  }

  const profile = result || account?.profile;

  return <>
    {!embedded && <header className="navigation"><div className="brand"><span className="brand-icon" aria-hidden="true">↗</span> Job Search</div><nav aria-label="Account"><AccountMenu account={account} /></nav></header>}
    <Container className={embedded ? "recommend embedded-resume" : "recommend"}>
      {!embedded && <header className="top"><h1>Find jobs for your resume</h1></header>}
      <form ref={fields} className="panel upload-panel" onSubmit={analyze}>
        <label className="upload-field">
          <strong>Resume PDF</strong>
          <input type="file" name="resume" accept=".pdf,application/pdf" required disabled={busy}
            onChange={event => {
              setFile(event.target.files?.[0] || null);
              setResult(null);
              setError("");
            }} />
          <small className="muted">Text-based PDF · Up to 5 MB and eight pages</small>
        </label>
        <label className="upload-field"><strong>Search country <span className="muted">(optional)</span></strong>
          <input name="location" type="text" maxLength={90} placeholder="Detected from resume, or enter India" disabled={busy} />
          <small className="muted">Searches across the whole country.</small>
        </label>
        <label className="upload-field"><strong>Target job title <span className="muted">(optional)</span></strong>
          <input name="role" type="text" maxLength={90} placeholder="For example, Accountant" disabled={busy} />
        </label>
        {allowAutomation && <label className="upload-field automation-retention">
          <span><input type="checkbox" name="keepForAutomation" value="yes" disabled={busy} /> Save for automation</span>
          <small className="muted">Keep this PDF in your account so automation can use it for applications you authorize.</small>
        </label>}
        <button className="primary" type="submit" disabled={!file || busy}>{busy ? "Reading your resume…" : "Find matches"}</button>
        <p className="muted">Your account keeps the extracted profile summary. The PDF is kept only if you choose to save it for automation.</p>
        {error && <p className="alert" role="alert">{error}</p>}
      </form>
      {profile && !busy && <div aria-live="polite" className="recommend-results">
        <section className="panel profile" aria-label="Suggested roles and skills">
          <h2>{profile.candidateName || "Uploaded resume"}</h2>
          {profile.resumeFile && <p className="muted">Uploaded resume · {profile.resumeFile}</p>}
          {profile.graduation && <p className="muted">Graduation {profile.graduation}</p>}
          <h3>Suggested roles</h3>
          {profile.roles.length ? <div className="tags">{profile.roles.map(role => <span className="badge" key={role}>{role}</span>)}</div>
            : <p className="muted">No clear role was identified. Enter a target job title to search the catalog.</p>}
          {!!profile.skills.length && <><h3>Skills found</h3><div className="tags">{profile.skills.map(skill => <span className="badge" key={skill}>{skill}</span>)}</div></>}
        </section>
        {!hasMatches(profile) && <p className="muted">Upload a resume to generate job matches.</p>}
        {result?.savedForAutomation && <p className="muted" role="status">This resume is ready in your Automation tab.</p>}
        {result?.profileSaved === false && <p className="muted" role="status">Matches are ready. The account profile could not be saved.</p>}
        {hasMatches(profile) && (embedded
          ? <div><button className="primary" type="button" onClick={onViewMatches}>View matches</button></div>
          : <RecommendationResults result={profile} />)}
      </div>}
    </Container>
  </>;
}
