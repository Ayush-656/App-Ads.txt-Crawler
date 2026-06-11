#!/usr/bin/env python3
"""
App-Ads.txt Crawler v2
  Tab 1 – Line Checker   : pivot table  (domains = rows, lines = columns, Yes / No / Error)
  Tab 2 – Network Finder : list every seller ID found for a given network/relation per domain
"""

import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Dict, List, Optional

import pandas as pd
import requests
import streamlit as st

# ── Page config ───────────────────────────────────────────────────────────────

st.set_page_config(
    page_title="App-Ads.txt Crawler",
    page_icon="🔍",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── CSS ───────────────────────────────────────────────────────────────────────

st.markdown("""
<style>
/* sidebar */
[data-testid="stSidebar"] {
    background: linear-gradient(180deg,#0f0c29,#302b63,#24243e);
}
[data-testid="stSidebar"] label,
[data-testid="stSidebar"] p,
[data-testid="stSidebar"] span,
[data-testid="stSidebar"] div { color:#dde1ff !important; }
[data-testid="stSidebar"] .stButton > button {
    background:linear-gradient(135deg,#667eea,#764ba2)!important;
    color:white!important; border:none!important;
    border-radius:10px!important; font-weight:700!important;
}
[data-testid="stSidebar"] hr { border-color:#444!important; }

/* hero banner */
.hero {
    background:linear-gradient(135deg,#667eea 0%,#764ba2 100%);
    padding:1.5rem 2rem; border-radius:14px; color:white;
    margin-bottom:1.4rem;
    box-shadow:0 4px 20px rgba(102,126,234,.35);
}
.hero h1 { margin:0; font-size:2rem; }
.hero p  { margin:.35rem 0 0; opacity:.88; font-size:1rem; }

/* metric tiles */
.metric-row { display:flex; gap:1rem; margin:1.2rem 0; flex-wrap:wrap; }
.tile {
    flex:1; min-width:120px; background:white;
    border-radius:12px; padding:1rem 1.2rem;
    box-shadow:0 2px 10px rgba(0,0,0,.07);
    border-top:4px solid #667eea;
}
.tile.green  { border-top-color:#22c55e; }
.tile.red    { border-top-color:#ef4444; }
.tile.amber  { border-top-color:#f59e0b; }
.tile-label  { font-size:.78rem; color:#6b7280; font-weight:600; letter-spacing:.04em; }
.tile-value  { font-size:2rem; font-weight:800; color:#111; }
</style>
""", unsafe_allow_html=True)

# ── Core logic ────────────────────────────────────────────────────────────────

def normalize_domain(raw: str) -> str:
    raw = raw.strip()
    raw = re.sub(r"^https?://", "", raw, flags=re.IGNORECASE)
    return raw.split("/")[0].split("?")[0].split("#")[0].lower().strip()


def parse_ads_line(raw: str) -> Optional[Dict]:
    """Return parsed dict or None for comments / blank / malformed lines."""
    raw = raw.strip()
    if not raw or raw.startswith("#"):
        return None
    raw = raw.split("#")[0].strip()
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) < 3:
        return None
    return {
        "domain":    parts[0].lower(),
        "seller_id": parts[1],
        "relation":  parts[2].upper(),
        "tag":       parts[3].lower() if len(parts) > 3 else "",
    }


def lines_match(file_entry: Dict, query: Dict) -> bool:
    if file_entry["domain"]            != query["domain"]:            return False
    if file_entry["seller_id"].lower() != query["seller_id"].lower(): return False
    if file_entry["relation"]          != query["relation"]:          return False
    if query["tag"] and file_entry["tag"].lower() != query["tag"]:    return False
    return True


def fetch_app_ads(domain: str, timeout: int = 12) -> Dict:
    headers = {"User-Agent": "AppAdsTxtCrawler/2.0"}
    for scheme in ("https", "http"):
        url = f"{scheme}://{domain}/app-ads.txt"
        try:
            r = requests.get(url, headers=headers, timeout=timeout, allow_redirects=True)
            if r.status_code == 200:
                return {"ok": True,  "text": r.text, "error": ""}
            if r.status_code == 404:
                return {"ok": False, "text": "",     "error": "404 Not Found"}
        except Exception:
            pass
    return {"ok": False, "text": "", "error": "Connection failed / timeout"}


def parse_domain_list(text: str) -> List[str]:
    seen, result = set(), []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        d = normalize_domain(line)
        if d and d not in seen:
            seen.add(d)
            result.append(d)
    return result


def parse_query_list(text: str) -> List[Dict]:
    result, seen = [], set()
    for line in text.splitlines():
        q = parse_ads_line(line)
        if q:
            key = make_query_key(q)
            if key not in seen:
                seen.add(key)
                result.append(q)
    return result


def make_query_key(q: Dict) -> str:
    parts = [q["domain"], q["seller_id"], q["relation"]]
    if q["tag"]:
        parts.append(q["tag"])
    return ", ".join(parts)


# ── Crawl workers ─────────────────────────────────────────────────────────────

def crawl_lines(domain: str, queries: List[Dict], timeout: int) -> List[Dict]:
    """Tab 1: one row per (domain, query)."""
    fetch = fetch_app_ads(domain, timeout)
    rows  = []
    if fetch["ok"]:
        entries = [e for ln in fetch["text"].splitlines()
                   if (e := parse_ads_line(ln)) is not None]
        for q in queries:
            match = next((e for e in entries if lines_match(e, q)), None)
            rows.append({"Domain": domain, "Line": make_query_key(q),
                         "Found": "Yes" if match else "No", "_ok": True, "_err": ""})
    else:
        for q in queries:
            rows.append({"Domain": domain, "Line": make_query_key(q),
                         "Found": "Error", "_ok": False, "_err": fetch["error"]})
    return rows


def crawl_network(domain: str, network: str, relation: str, timeout: int) -> Dict:
    """Tab 2: find all seller IDs for a network+relation in a single domain."""
    fetch = fetch_app_ads(domain, timeout)
    if not fetch["ok"]:
        return {"Domain": domain, "Seller IDs": "", "Count": 0,
                "Found": "Error", "_ok": False, "_err": fetch["error"]}
    entries = [e for ln in fetch["text"].splitlines()
               if (e := parse_ads_line(ln)) is not None]
    matching = [e for e in entries
                if e["domain"] == network.lower()
                and (not relation or e["relation"] == relation.upper())]
    ids = [e["seller_id"] for e in matching]
    return {"Domain": domain, "Seller IDs": ", ".join(ids),
            "Count": len(ids), "Found": "Yes" if ids else "No",
            "_ok": True, "_err": ""}


def run_parallel(domain_list: List[str], task_fn, workers: int):
    """Generic threaded crawl with live progress bar."""
    all_results, completed, total = [], 0, len(domain_list)
    prog = st.progress(0.0, text=f"Starting — 0/{total} domains")
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        fmap = {pool.submit(task_fn, d): d for d in domain_list}
        for fut in as_completed(fmap):
            dom = fmap[fut]
            try:
                res = fut.result()
                (all_results.extend if isinstance(res, list) else all_results.append)(res)
            except Exception as exc:
                pass
            completed += 1
            prog.progress(completed / total,
                          text=f"🔄 {completed}/{total} — {dom}  "
                               f"({round(time.time()-t0,1)}s elapsed)")
    prog.progress(1.0, text=f"✅ Done in {round(time.time()-t0,1)}s")
    return all_results


# ── Pandas style helpers ──────────────────────────────────────────────────────

def _cell_style(val):
    if val == "Yes":   return "background-color:#dcfce7;color:#166534;font-weight:700"
    if val == "No":    return "background-color:#fee2e2;color:#991b1b;font-weight:700"
    if val == "Error": return "background-color:#fef3c7;color:#92400e;font-weight:700"
    return ""


def apply_style(df: pd.DataFrame, subset=None) -> pd.io.formats.style.Styler:
    try:
        return df.style.map(_cell_style, subset=subset)
    except AttributeError:               # pandas < 2.1
        return df.style.applymap(_cell_style, subset=subset)


def metric_html(tiles: list) -> str:
    """tiles = list of (label, value, css_class)"""
    parts = []
    for label, value, cls in tiles:
        parts.append(
            f'<div class="tile {cls}">'
            f'<div class="tile-label">{label}</div>'
            f'<div class="tile-value">{value}</div></div>'
        )
    return f'<div class="metric-row">{"".join(parts)}</div>'


# ── Session state ─────────────────────────────────────────────────────────────

for _k in ("std_raw", "std_keys", "finder_df", "finder_meta"):
    if _k not in st.session_state:
        st.session_state[_k] = None

# ── Header ────────────────────────────────────────────────────────────────────

st.markdown("""
<div class="hero">
  <h1>🔍 App-Ads.txt Crawler</h1>
  <p>
    <b>Line Checker</b>: pivot table — domains as rows, checked lines as columns, Yes / No per cell.<br>
    <b>Network Finder</b>: find every Seller ID for a given ad-network and relation across all domains.
  </p>
</div>
""", unsafe_allow_html=True)

# ── Sidebar ───────────────────────────────────────────────────────────────────

with st.sidebar:
    st.markdown("## ⚙️ Configuration")
    st.markdown("### 🌐 Domains to crawl")

    dm = st.radio("Domain input", ["📁 Upload .txt", "✏️ Paste text"],
                  key="dm", horizontal=True, label_visibility="collapsed")
    domains_raw = ""
    if dm == "📁 Upload .txt":
        df_upload = st.file_uploader("domains.txt  —  one domain per line",
                                     type="txt", key="d_up")
        if df_upload:
            domains_raw = df_upload.read().decode("utf-8", errors="replace")
    else:
        domains_raw = st.text_area(
            "Domains", key="d_txt", height=160, label_visibility="collapsed",
            placeholder="apps.mxplayer.in\nbattleprime.com\nbeautyplus.com\n…"
        )

    domain_list = parse_domain_list(domains_raw) if domains_raw.strip() else []
    if domain_list:
        st.success(f"✔ {len(domain_list)} domain(s) ready")

    st.divider()
    st.markdown("### ⚡ Settings")
    workers = st.slider("Parallel workers", 1, 30, 8,
                        help="Domains crawled simultaneously")
    timeout = st.slider("Timeout per domain (s)", 5, 30, 10)


# ── Tabs ──────────────────────────────────────────────────────────────────────

tab1, tab2 = st.tabs(["📋  Line Checker", "🔎  Network Finder"])


# ─────────────────────────────────────────────────────────────────────────────
# TAB 1 — Line Checker
# ─────────────────────────────────────────────────────────────────────────────

with tab1:

    st.markdown("#### Lines to check")
    st.caption("Format per line:  `domain, seller_id, relation`  or  "
               "`domain, seller_id, relation, tag`")

    lm = st.radio("Lines input", ["📁 Upload .txt", "✏️ Paste text"],
                  key="lm", horizontal=True)
    lines_raw = ""
    if lm == "📁 Upload .txt":
        lf_upload = st.file_uploader(
            "lines.txt", type="txt", key="l_up",
            help="One entry per line: domain, seller_id, relation[, tag]")
        if lf_upload:
            lines_raw = lf_upload.read().decode("utf-8", errors="replace")
    else:
        lines_raw = st.text_area(
            "Lines", key="l_txt", height=160,
            placeholder=(
                "google.com, pub-6968738577620513, RESELLER, f08c47fec0942fa0\n"
                "smartadserver.com, 5427, RESELLER, 060d053dcf45cbf3\n"
                "video.unrulymedia.com, 906189653, RESELLER"
            )
        )

    query_list = parse_query_list(lines_raw) if lines_raw.strip() else []
    if query_list:
        st.caption(f"✔ {len(query_list)} line(s) loaded (duplicates removed)")

    if st.button("🚀 Run Line Check", type="primary", key="run_std"):
        if not domain_list:
            st.error("⚠️ Add domains in the sidebar first.")
        elif not query_list:
            st.error("⚠️ Provide at least one line to check above.")
        else:
            _ql  = query_list[:]      # snapshot
            _to  = timeout
            raw  = run_parallel(domain_list,
                                lambda d: crawl_lines(d, _ql, _to),
                                workers)
            st.session_state.std_raw  = raw
            st.session_state.std_keys = [make_query_key(q) for q in _ql]

    # ── Results ───────────────────────────────────────────────────────────────
    if st.session_state.std_raw:
        raw_rows     = st.session_state.std_raw
        ordered_keys = st.session_state.std_keys or []

        df_long = pd.DataFrame(raw_rows)
        yes_n   = (df_long["Found"] == "Yes").sum()
        no_n    = (df_long["Found"] == "No").sum()
        err_n   = (df_long["Found"] == "Error").sum()
        total_n = len(df_long)
        pct     = round(yes_n / total_n * 100, 1) if total_n else 0

        st.markdown(metric_html([
            ("TOTAL CHECKS",  f"{total_n:,}", ""),
            ("YES",           f"{yes_n:,}",   "green"),
            ("NO",            f"{no_n:,}",    "red"),
            ("FETCH ERRORS",  f"{err_n:,}",   "amber"),
            ("FOUND RATE",    f"{pct}%",       ""),
        ]), unsafe_allow_html=True)

        # Build pivot
        try:
            pivot = df_long.pivot_table(
                index="Domain", columns="Line", values="Found", aggfunc="first"
            )
            # Restore original column order
            ordered_cols = [k for k in ordered_keys if k in pivot.columns]
            pivot = pivot[ordered_cols]
            pivot.index.name   = None
            pivot.columns.name = None

            # Promote Domain index → first regular column
            disp = pivot.copy()
            disp.insert(0, "Crawled Domain", pivot.index)
            disp = disp.reset_index(drop=True)

            val_cols = [c for c in disp.columns if c != "Crawled Domain"]
            styled   = apply_style(disp, subset=val_cols)

            st.divider()
            st.subheader("📊 Results  —  Domains × Lines")
            st.dataframe(styled, use_container_width=True, hide_index=True)
            st.caption("Rows = crawled domains  ·  Columns = lines checked  ·  "
                       "Values = **Yes** / **No** / **Error**")

        except Exception as exc:
            st.warning(f"Pivot failed ({exc}); showing flat view instead.")
            st.dataframe(df_long[["Domain", "Line", "Found"]],
                         use_container_width=True, hide_index=True)
            disp = df_long[["Domain", "Line", "Found"]].copy()
            disp.rename(columns={"Domain": "Crawled Domain"}, inplace=True)

        # Fetch error detail
        err_rows = df_long[df_long["Found"] == "Error"][["Domain","_err"]].drop_duplicates()
        if not err_rows.empty:
            with st.expander(f"⚠️ {len(err_rows)} fetch error(s)"):
                st.dataframe(err_rows.rename(columns={"_err": "Error"}),
                             use_container_width=True, hide_index=True)

        # Export
        st.divider()
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        c1, c2 = st.columns(2)
        with c1:
            st.download_button(
                "⬇️ Export pivot table (CSV)",
                data=disp.to_csv(index=False).encode(),
                file_name=f"line_checker_pivot_{ts}.csv", mime="text/csv",
                use_container_width=True)
        with c2:
            flat = df_long[["Domain", "Line", "Found"]].copy()
            flat.rename(columns={"Domain": "Crawled Domain"}, inplace=True)
            st.download_button(
                "⬇️ Export flat list (CSV)",
                data=flat.to_csv(index=False).encode(),
                file_name=f"line_checker_flat_{ts}.csv", mime="text/csv",
                use_container_width=True)


# ─────────────────────────────────────────────────────────────────────────────
# TAB 2 — Network Finder
# ─────────────────────────────────────────────────────────────────────────────

with tab2:

    st.markdown("#### Find all entries for a specific ad network")
    st.caption(
        "The crawler fetches each domain's `app-ads.txt` and lists **every Seller ID** "
        "that matches the ad-network and relation you enter.  "
        "Multiple IDs are shown comma-separated in one cell."
    )

    nc1, nc2 = st.columns([2, 1])
    with nc1:
        network_input = st.text_input(
            "Ad Network domain", value="xapads.com",
            placeholder="xapads.com", key="net_in")
    with nc2:
        relation_sel = st.selectbox(
            "Relation to look for",
            ["DIRECT", "RESELLER", "Any"],
            key="rel_sel")

    if st.button("🔎 Find Entries", type="primary", key="run_finder"):
        if not domain_list:
            st.error("⚠️ Add domains in the sidebar first.")
        elif not network_input.strip():
            st.error("⚠️ Enter an ad-network domain.")
        else:
            _net = normalize_domain(network_input)
            _rel = "" if relation_sel == "Any" else relation_sel
            _to  = timeout
            rows = run_parallel(domain_list,
                                lambda d: crawl_network(d, _net, _rel, _to),
                                workers)
            st.session_state.finder_df   = pd.DataFrame(rows)
            st.session_state.finder_meta = (_net, relation_sel)

    # ── Results ───────────────────────────────────────────────────────────────
    if st.session_state.finder_df is not None:
        df_f = st.session_state.finder_df
        net_lbl, rel_lbl = st.session_state.finder_meta or ("", "")

        yes_f  = (df_f["Found"] == "Yes").sum()
        no_f   = (df_f["Found"] == "No").sum()
        err_f  = (df_f["Found"] == "Error").sum()
        total_f = len(df_f)

        st.markdown(metric_html([
            ("DOMAINS CHECKED", f"{total_f:,}", ""),
            ("YES — entry found", f"{yes_f:,}", "green"),
            ("NO  — not found",   f"{no_f:,}",  "red"),
            ("FETCH ERRORS",      f"{err_f:,}",  "amber"),
        ]), unsafe_allow_html=True)

        st.divider()
        st.subheader(f"📊 {net_lbl}  ·  {rel_lbl}")

        # Filters
        fc1, fc2 = st.columns(2)
        with fc1:
            sf = st.multiselect("Filter by Found",
                                ["Yes", "No", "Error"],
                                default=["Yes", "No", "Error"], key="ff_s")
        with fc2:
            dom_f = st.multiselect("Filter by domain",
                                   sorted(df_f["Domain"].unique().tolist()),
                                   default=[], key="ff_d")

        view_f = df_f[df_f["Found"].isin(sf)].copy()
        if dom_f:
            view_f = view_f[view_f["Domain"].isin(dom_f)]

        COLS   = ["Domain", "Seller IDs", "Count", "Found"]
        disp_f = view_f[COLS].copy()
        styled_f = apply_style(disp_f, subset=["Found"])

        st.dataframe(
            styled_f, use_container_width=True, hide_index=True,
            column_config={
                "Domain":     st.column_config.TextColumn("Domain",    width="medium"),
                "Seller IDs": st.column_config.TextColumn(
                    f"Seller ID(s)  [{rel_lbl}]  — comma-separated if multiple",
                    width="large"),
                "Count":      st.column_config.NumberColumn("Count",   width="small"),
                "Found":      st.column_config.TextColumn("Found",     width="small"),
            }
        )
        st.caption(f"Showing {len(view_f):,} of {total_f:,} domains")

        # Fetch error detail
        err_rows_f = df_f[df_f["Found"] == "Error"][["Domain","_err"]].drop_duplicates()
        if not err_rows_f.empty:
            with st.expander(f"⚠️ {len(err_rows_f)} fetch error(s)"):
                st.dataframe(err_rows_f.rename(columns={"_err": "Error"}),
                             use_container_width=True, hide_index=True)

        # Export
        st.divider()
        ts2 = datetime.now().strftime("%Y%m%d_%H%M%S")
        st.download_button(
            "⬇️ Export Network Finder results (CSV)",
            data=disp_f.to_csv(index=False).encode(),
            file_name=f"network_finder_{net_lbl}_{ts2}.csv",
            mime="text/csv", use_container_width=True)
