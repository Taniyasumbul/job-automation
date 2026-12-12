"use client";

import { useState } from "react";

const contactFields = [
  ["first_name", "First name", "text", true, "given-name"],
  ["last_name", "Last name", "text", false, "family-name"],
  ["email", "Application email", "email", true, "email"],
  ["phone", "Phone with country code", "tel", true, "tel"],
  ["current_location", "Current city and country", "text", false],
  ["linkedin", "LinkedIn", "text", false],
  ["github", "GitHub", "text", false],
  ["portfolio", "Portfolio", "text", false],
];

export default function ApplicationDetails({ defaults, settings, signature, saving, save }) {
  const [contact, setContact] = useState(signature ? settings.application_contact : defaults);
  const [authorization, setAuthorization] = useState(settings.work_authorization);
  const [sponsorship, setSponsorship] = useState(settings.sponsorship_required);
  const [start, setStart] = useState(settings.earliest_start_date);
  const [confirmed, setConfirmed] = useState(false);

  return <section className="panel profile application-details" aria-label="Application details">
    <h2>Application details</h2>
    <p className="muted">Review what employers receive. Application email is separate from your login email.</p>
    <form className="settings" onSubmit={event => {
      event.preventDefault();
      if (confirmed) save({ contact, work_authorization: authorization, sponsorship_required: sponsorship, earliest_start_date: start });
    }}>
      {contactFields.map(([key, label, type, required, autocomplete]) =>
        <label key={key}>{label}
          <input value={contact[key] || ""} type={type} required={required} autoComplete={autocomplete}
            onChange={event => {
              setContact(previous => ({ ...previous, [key]: event.target.value }));
              setConfirmed(false);
            }} />
        </label>
      )}
      <label>Work authorization<input value={authorization} onChange={event => { setAuthorization(event.target.value); setConfirmed(false); }} /></label>
      <label>Sponsorship required<select value={String(sponsorship)}
        onChange={event => { setSponsorship(JSON.parse(event.target.value)); setConfirmed(false); }}>
        <option value="null">Answer during review</option><option value="true">Yes</option><option value="false">No</option>
      </select></label>
      <label>Earliest start date<input type="date" value={start} onChange={event => { setStart(event.target.value); setConfirmed(false); }} /></label>
      <label className="confirm-contact"><input type="checkbox" checked={confirmed} onChange={event => setConfirmed(event.target.checked)} />
        I confirm these details for employer applications.
      </label>
      <button className="primary" type="submit" disabled={!confirmed || saving}>{saving ? "Saving…" : "Save application details"}</button>
    </form>
  </section>;
}
