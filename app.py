"""Job Automation app. Run with ./start.sh (or: .venv/bin/streamlit run app.py)."""
import json
import subprocess
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

from jobbot import db, llm, pipeline, sources
from jobbot import tracker
from jobbot.settings import load_settings
from jobbot.profile import DATA, RESUME_PATH, build_profile, load_profile, save_profile

st.set_page_config(page_title="Job Automation", page_icon="💼", layout="wide")
ROOT = llm.ROOT


def csv(xs):
    return ", ".join(xs)


def uncsv(s):
    return [x.strip() for x in s.split(",") if x.strip()]


# ---------------- sidebar: credentials ----------------
with st.sidebar:
    st.header("Setup")
    if llm.has_credentials():
        st.success("Anthropic API key found")
    else:
        st.warning("No Anthropic API key. Resume analysis, AI scoring and tailoring need one.")
        key = st.text_input("Paste API key (saved to .env on this Mac only)", type="password")
        if st.button("Save key") and key.strip():
            (ROOT / ".env").write_text(f"ANTHROPIC_API_KEY={key.strip()}\n")
            st.rerun()
    st.caption(f"Tracking {len(sources.load_companies())} companies · edit data/companies.json to add more")

profile = load_profile()
st.title("💼 Job Automation")
tab1, tab2, tab3 = st.tabs(["1 · Resume", "2 · Find & apply", "3 · Tracker"])

# ---------------- 1. resume -> profile ----------------
with tab1:
    st.subheader("Upload a resume")
    up = st.file_uploader("Resume (PDF)", type=["pdf"])
    if st.button("Analyze resume", type="primary", disabled=up is None):
        DATA.mkdir(exist_ok=True)
        tmp = DATA / "upload.pdf"
        tmp.write_bytes(up.getvalue())
        with st.spinner("Reading resume and building search profile..."):
            profile = build_profile(tmp)
            db.reset_scores()
        st.success("Profile ready. Review it below, then go to step 2.")

    if profile:
        st.divider()
        st.subheader(f"Search profile: {profile.first_name} {profile.last_name}")
        st.caption(f"{profile.seniority.replace('_', ' ')} · graduation {profile.graduation} · {profile.current_location}")
        with st.form("profile"):
            c1, c2 = st.columns(2)
            c1.write(", ".join(profile.target_roles))
            locs = c1.text_area("Locations", csv(profile.preferred_locations))
            remote = c2.selectbox("Remote preference", [None, True, False],
                                  index=[None, True, False].index(load_settings().open_to_remote))
            if st.form_submit_button("Save preferences"):
                profile = profile.model_copy(update=dict(preferred_locations=uncsv(locs), open_to_remote=bool(remote)))
                save_profile(profile, remote)
                db.reset_scores()
                st.success("Saved. Scores will be recalculated on the next search.")
        with st.expander("Summary & top skills"):
            st.write(profile.summary)
            st.write(csv(profile.top_skills))

# ---------------- 2. search, tailor, apply ----------------
with tab2:
    if not profile:
        st.info("Upload a resume in step 1 first.")
    else:
        b1, b2 = st.columns(2)
        if b1.button("🔎 Search jobs now", type="primary"):
            with st.status("Searching...", expanded=True) as s:
                stats = pipeline.run_search(profile, progress=s.write)
                s.update(label=f"{stats['matching']} eligible matches", state="complete")
                if stats["errors"]:
                    st.warning("Some problems:\n- " + "\n- ".join(stats["errors"][:10]))
        if b2.button("➕ Discover more companies", disabled=not llm.has_credentials()):
            with st.status("Finding companies...", expanded=True) as s:
                found = pipeline.discover_companies(profile, progress=s.write)
                s.update(label=f"Added companies: {', '.join(f['name'] for f in found) or 'none'}", state="complete")

        ids = pipeline.last_search_ids() or []
        f1, f2 = st.columns(2)
        min_score = f1.slider("Minimum fit score", 0, 100, load_settings().match_threshold)
        show = f2.multiselect("Status", db.STATUSES, default=["new", "materials_ready", "form_opened"])
        rows = [r for r in db.scored(min_score, ids) if r["status"] in show]
        if not rows:
            st.info("No jobs to show yet. Click **Search jobs now** (or lower the minimum score).")
        else:
            df = pd.DataFrame([{"Score": r["score"], "Fit": r["verdict"], "Company": r["company"], "Title": r["title"],
                                "Location": r["location"], "Status": r["status"], "Link": r["url"]} for r in rows])
            st.dataframe(df, use_container_width=True, hide_index=True,
                         column_config={"Link": st.column_config.LinkColumn("Job page", display_text="open")})
            labels = {r["id"]: f"{r['score']:>3} · {r['company']} · {r['title']}" for r in rows}
            jid = st.selectbox("Work on a job", list(labels), format_func=labels.get)
            r = db.get(jid)
            st.markdown(f"### {r['title']} — {r['company']}\n{r['location']} · [job page]({r['url']}) · score **{r['score']}** ({r['verdict']})")
            st.write(r["reason"])
            m1, m2 = st.columns(2)
            m1.markdown("**Matches**\n" + "".join(f"\n- {x}" for x in json.loads(r["matched"] or "[]")))
            m2.markdown("**Gaps**\n" + "".join(f"\n- {x}" for x in json.loads(r["missing"] or "[]")))
            with st.expander("Full job description"):
                st.text(r["description"])

            a1, a2, a3 = st.columns(3)
            if a1.button("Generate tailored resume"):
                from jobbot.tailor import make_materials
                with st.spinner("Tailoring (about a minute)..."):
                    make_materials(jid, profile)
                st.rerun()
            if a2.button("🌐 Open application & pre-fill"):
                subprocess.Popen([sys.executable, "-m", "jobbot.apply", jid], cwd=ROOT,
                                 stdout=open(DATA / "apply.log", "a"), stderr=subprocess.STDOUT)
                st.info("A browser window is opening with the form pre-filled. Check everything, answer the "
                        "remaining questions and click Submit yourself, then mark it Applied here.")
            new_status = a3.selectbox("Status", db.STATUSES, index=db.STATUSES.index(r["status"]), key=f"st_{jid}")
            if new_status != r["status"]:
                db.set_status(jid, new_status)
                tracker.export_applications()
                st.rerun()

            if r["materials_dir"] and Path(r["materials_dir"]).exists():
                d = Path(r["materials_dir"])
                st.markdown(f"**Materials** in `{d}`")
                cols = st.columns(4)
                for i, f in enumerate(sorted(d.glob("*.pdf")) + [d / "notes.md"]):
                    if f.exists():
                        cols[i % 4].download_button(f.name, f.read_bytes(), file_name=f.name, key=f"dl_{jid}_{f.name}")
                with st.expander("Grounded answers and skill gaps"):
                    st.markdown((d / "notes.md").read_text())


# ---------------- 3. tracker ----------------
with tab3:
    with db.conn() as c:
        counts = dict(c.execute("SELECT status, COUNT(*) FROM jobs WHERE score IS NOT NULL GROUP BY status").fetchall())
        active = c.execute("SELECT company, title, status, score, updated, url FROM jobs WHERE status != 'new' "
                           "ORDER BY updated DESC").fetchall()
    cols = st.columns(len(db.STATUSES))
    for col, s in zip(cols, db.STATUSES):
        col.metric(s.replace("_", " "), counts.get(s, 0))
    if active:
        st.dataframe(pd.DataFrame([dict(x) for x in active]), use_container_width=True, hide_index=True,
                     column_config={"url": st.column_config.LinkColumn("Job page", display_text="open")})
