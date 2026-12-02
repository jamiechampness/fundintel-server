"""Watchtower batch runner (POC). Works through a list of ISINs one at a time
in a background thread so the web request returns at once. Results are held
in memory (cleared on redeploy) - fine for the proof of concept."""
import json, os, threading, time
from datetime import date
from watchtower import (run_checks, summarise, exceptions, write_html, write_csv,
                        EXCEPTIONS)

_HERE = os.path.dirname(os.path.abspath(__file__))
STATE = {"running": False, "started": None, "finished": None, "total": 0,
         "done": 0, "current": None, "rows": [], "errors": [], "stop": False, "failed": set(), "unlisted": [],
         "platforms": ["Morningstar"]}
_lock = threading.Lock()
PLATFORM = "Morningstar"   # (kept for compatibility)
DOCS = ("KIID", "FACTSHEET")
SRC_ONLY = ("REPORT_ANNUAL", "REPORT_INTERIM")


def load_isins():
    with open(os.path.join(_HERE, "watchtower_isins.json")) as f:
        return json.load(f)


def pick(n, isins):
    """n evenly spaced funds (a spread of umbrellas/classes), or all."""
    if not n or n >= len(isins):
        return list(isins)
    step = len(isins) / float(n)
    return [isins[int(i * step)] for i in range(n)]


INTERIM_NAME = {"Morningstar": "Semi-Annual Report"}      # default: "Interim Report"


def _check_one(item, fetch_source, platforms):
    """platforms: {name: fetch(isin) -> {doc_type: date}}. A platform that
    errors is recorded as 'could not check' for that fund only; it never
    drops the other platforms and is never reported as MISSING."""
    isin = item["isin"]
    src = fetch_source(isin)["dates"]
    got = {}
    for name, fn in platforms.items():
        try:
            got[name] = fn(isin)
        except Exception as e:
            STATE["failed"].add((isin, name))
            if type(e).__name__ == "NotListed":      # normal answer, not an error
                STATE["unlisted"].append({"isin": isin, "name": item["name"], "platform": name})
                continue
            STATE["errors"].append({"isin": isin, "name": item["name"], "platform": name,
                                    "error": str(e)[:300]})

    def newest(d):
        c = [(d[k], k) for k in ("REPORT_ANNUAL", "REPORT_INTERIM") if d.get(k)]
        return max(c) if c else (None, None)
    rows = []
    for d in DOCS:
        r = {"isin": isin, "name": item["name"], "doc_type": d, "source": src.get(d)}
        for n, docs in got.items():
            r[n] = docs.get(d)
        rows.append(r)
    sd, sk = newest(src)
    r = {"isin": isin, "name": item["name"], "doc_type": "REPORT", "source": sd,
         "label": {"REPORT_ANNUAL": "Annual Report",
                   "REPORT_INTERIM": "Interim Report"}.get(sk, "Report"),
         "plat_labels": {}}
    for n, docs in got.items():
        pd_, pk = newest(docs)
        r[n] = pd_
        r["plat_labels"][n] = ("Annual Report" if pk == "REPORT_ANNUAL" else
                               INTERIM_NAME.get(n, "Interim Report"))
    rows.append(r)
    return rows


def run(items, fetch_source, platforms, pause=1.0):
    with _lock:
        STATE.update(running=True, started=time.time(), finished=None,
                     total=len(items), done=0, rows=[], errors=[], stop=False,
                     failed=set(), unlisted=[], platforms=list(platforms))
    for item in items:
        if STATE["stop"]:
            break
        STATE["current"] = item["isin"]
        try:
            STATE["rows"].extend(_check_one(item, fetch_source, platforms))
        except Exception as e:      # source failed: nothing to compare against
            STATE["errors"].append({"isin": item["isin"], "name": item["name"],
                                    "platform": "Dimensional", "error": str(e)[:300]})
        STATE["done"] += 1
        time.sleep(pause)
    STATE.update(running=False, finished=time.time(), current=None)


def start(n=None):
    if STATE["running"]:
        return False
    from watchtower_dimensional import fetch_source_dates
    from watchtower_morningstar import fetch_documents, isin_to_msid
    platforms = {"Morningstar": lambda isin: fetch_documents(isin_to_msid(isin))}
    try:
        from watchtower_fidelity import fetch_documents as fid_docs
        platforms["Fidelity Adviser"] = fid_docs
    except Exception as e:                      # never block Morningstar
        print("Fidelity reader not loaded:", e)
    items = pick(n, load_isins())
    t = threading.Thread(target=run, args=(items, fetch_source_dates, platforms),
                         daemon=True)
    t.start()
    return True


FID_POST_WINDOW = 62     # days a posting date may follow the factsheet's own date
LABELS = {"KIID": "KIID", "FACTSHEET": "Factsheet"}


def _action(x):
    lab = x.get("label") or LABELS.get(x["doc_type"], x["doc_type"])
    sd, pdt = x["source_date"], x["platform_date"]
    if x["status"] in ("STALE", "MISSING"):
        held = ("%s (%s)" % (x.get("plat_label") or lab, pdt)) if pdt else "none"
        return "Upload %s (%s). %s holds %s." % (lab, sd, x["platform"], held)
    if x["status"] == "AHEAD":
        return "%s is newer than Dimensional (%s vs %s): check the Dimensional page." % (
            x["platform"], pdt, sd)
    return ""


def results():
    res = run_checks(STATE["rows"], STATE.get("platforms") or [PLATFORM], today=date.today())
    for x in res:
        x["action"] = _action(x)
    for x in res:          # Fidelity shows the date a factsheet was POSTED, not its as-of
        if (x["platform"] == "Fidelity Adviser" and x["doc_type"] == "FACTSHEET"
                and x["status"] == "AHEAD" and x["source_date"] and x["platform_date"]
                and 0 < (x["platform_date"] - x["source_date"]).days <= FID_POST_WINDOW):
            x["status"], x["action"] = "IN_DATE", ""
            x["note"] = "posted date"
    failed = STATE.get("failed", set())
    return [x for x in res if (x["isin"], x["platform"]) not in failed]


def status():
    s = {k: STATE[k] for k in ("running", "total", "done", "current")}
    s["error_count"] = len(STATE["errors"])
    s["exceptions_so_far"] = len(exceptions(results()))
    return s
