export function hasMatches(profile) {
  return Array.isArray(profile?.jobs) && Array.isArray(profile?.related);
}

export default function RecommendationResults({ result, showHeading = true }) {
  const source = [result.candidateName, result.resumeFile].filter(Boolean).join(" · ");
  return <div className="recommend-results">
        <section aria-label="Recommended jobs">
          {showHeading && <h2>Job matches</h2>}
          <p className="muted">Based on {source || "your uploaded resume"}</p>
          <p className="muted">{result.count} scored matches{result.locations.length ? ` · ${result.locations.join(", ")}` : ""}{result.count > result.jobs.length ? ` · Top ${result.jobs.length} shown` : ""}</p>
          {Number.isInteger(result.catalogSize) && <p className="muted">{result.catalogLocationCount} listings in your search area · {result.catalogSize} listings in the catalog at search time</p>}
          {result.jobs.length ? <ul className="recommend-jobs">
            {result.jobs.map(job => <li className="panel" key={job.url}>
              <div><strong>{job.title}</strong><span className="score">{job.score}% fit</span></div>
              <p className="muted">{job.company}{job.location && ` · ${job.location}`}</p>
              {!!job.matched.length && <p>Matched skills: {job.matched.join(", ")}</p>}
              <a href={job.url} target="_blank" rel="noreferrer">View posting ↗</a>
            </li>)}
          </ul> : <p className="muted">{result.catalogSize === 0
            ? "The job catalog had no listings when this search ran. Once listings load, upload your resume again to refresh your matches."
            : result.related?.length
              ? "No scored matches for this resume and location. Review the related postings below."
              : "No scored matches for this resume and location. Try a different job title or search country."}</p>}
        </section>
        {!!result.related?.length && <section aria-label="Related postings">
          <h2>Related postings</h2>
          <p className="muted">These titles match a suggested role. Review the employer’s requirements before applying.</p>
          <ul className="recommend-jobs">{result.related.map(job => <li className="panel" key={job.url}>
            <div><strong>{job.title}</strong><span className="badge">{job.reason}</span></div>
            <p className="muted">{job.company}{job.location && ` · ${job.location}`}</p>
            <a href={job.url} target="_blank" rel="noreferrer">View posting ↗</a>
          </li>)}</ul>
        </section>}
  </div>;
}
