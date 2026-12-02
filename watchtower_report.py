"""Watchtower report page: platforms side by side. Pure rendering - no scraping."""
import html
from datetime import date

DOC_ORDER = ["KIID", "FACTSHEET", "REPORT"]
DOC_NAME = {"KIID": "KIID", "FACTSHEET": "Factsheet", "REPORT": "Current report"}
COL = {"IN_DATE": ("#166534", "#dcfce7"), "STALE": ("#9a3412", "#ffedd5"),
       "MISSING": ("#991b1b", "#fee2e2"), "AHEAD": ("#5b21b6", "#ede9fe"),
       "NO_SOURCE": ("#475569", "#e2e8f0")}
EXC = ("STALE", "MISSING", "AHEAD")
E = html.escape


def _badge(status, text):
    fg, bg = COL.get(status, ("#333", "#eee"))
    return ("<span style='background:%s;color:%s;padding:2px 8px;border-radius:10px;"
            "font-size:12px;font-weight:600;white-space:nowrap'>%s</span>" % (bg, fg, E(text)))


def _pct(rs):
    j = [x for x in rs if x["status"] != "NO_SOURCE"]
    ok = sum(1 for x in j if x["status"] == "IN_DATE")
    return (ok, len(j), round(100.0 * ok / len(j), 1) if j else None)


def render(res, st, errors, platforms, source_name="Dimensional", unlisted=()):
    P = platforms
    ul = {(u['isin'], u['platform']) for u in unlisted}
    # ---- summary grid: documents x platforms
    summ = ["<table class=g><tr><th>Document" + "".join("<th>%s" % E(p) for p in P) + "</tr>"]
    for d in DOC_ORDER + [None]:
        row = ["<tr><td><b>%s</b>" % ("All documents" if d is None else DOC_NAME[d])]
        for p in P:
            ok, n, pc = _pct([x for x in res if x["platform"] == p and (d is None or x["doc_type"] == d)])
            cell = "-" if pc is None else "<b>%s%%</b> <span class=m>%d of %d in date</span>" % (pc, ok, n)
            row.append("<td>" + cell)
        summ.append("".join(row) + "</tr>")
    summ.append("</table>")

    # ---- pivot: (isin, doc) -> platform results
    piv, order = {}, []
    for x in res:
        k = (x["isin"], x["doc_type"])
        if k not in piv:
            piv[k] = {"name": x["name"], "label": x.get("label"), "src": x["source_date"], "p": {}}
            order.append(k)
        piv[k]["p"][x["platform"]] = x
    rank = {d: i for i, d in enumerate(DOC_ORDER)}
    order.sort(key=lambda k: (k[0], rank.get(k[1], 9)))

    side = ["<table class='g big' id=side><tr><th>ISIN<th>Fund<th>Document<th>%s" % E(source_name)
            + "".join("<th>%s" % E(p) for p in P) + "</tr>"]
    for k in order:
        v = piv[k]
        if v["src"] is None:
            continue                      # not judged: listed separately
        has_exc = any(v["p"].get(p) and v["p"][p]["status"] in EXC for p in P)
        cells = []
        for p in P:
            x = v["p"].get(p)
            if not x:
                cells.append("<td>%s" % (_badge("NO_SOURCE", "Not listed") if (k[0], p) in ul
                                         else "<span class=m>not checked</span>"))
            else:
                cells.append("<td>%s<br><span class=m>%s</span>" % (
                    _badge(x["status"], x["status"].replace("_", " ").title()),
                    x["platform_date"] or "no document"))
        side.append("<tr data-exc=%d><td>%s<td>%s<td>%s<td>%s%s</tr>" % (
            1 if has_exc else 0, k[0], E(v["name"]),
            E(v["label"] if k[1] == "REPORT" and v["label"] else DOC_NAME.get(k[1], k[1])),
            v["src"], "".join(cells)))
    side.append("</table>")

    # ---- action tabs per platform
    acts = {}
    for p in P:
        rows = [x for x in res if x["platform"] == p and x["status"] in EXC]
        rows.sort(key=lambda x: (x["status"], x["isin"], x["doc_type"]))
        t = ["<p class=m>%d exceptions for %s</p><table class=g><tr><th>ISIN<th>Fund<th>Document"
             "<th>Status<th>Action</tr>" % (len(rows), E(p))]
        for x in rows:
            t.append("<tr><td>%s<td>%s<td>%s<td>%s<td>%s</tr>" % (
                x["isin"], E(x["name"]), E(x.get("label") or DOC_NAME.get(x["doc_type"], x["doc_type"])),
                _badge(x["status"], x["status"].title()), E(x.get("action", ""))))
        t.append("</table>")
        acts[p] = "".join(t)

    # ---- not judged / could not check
    extra = []
    unj = sorted({(x["isin"], x["name"], x.get("label") or DOC_NAME.get(x["doc_type"], x["doc_type"]))
                  for x in res if x["status"] == "NO_SOURCE"})
    if unj:
        extra.append("<h3>Not judged: no %s date found (%d)</h3><table class=g>%s</table>" % (
            E(source_name), len(unj),
            "".join("<tr><td>%s<td>%s<td>%s</tr>" % (a, E(b), E(c)) for a, b, c in unj)))
    if unlisted:
        extra.append("<h3>Not listed on the platform (%d)</h3><p class=m>The platform has no page for "
                     "this share class. This is not counted as a problem.</p><table class=g>%s</table>" % (
            len(unlisted), "".join("<tr><td>%s<td>%s<td>%s</tr>" % (
                u["isin"], E(u["name"]), E(u["platform"])) for u in unlisted)))
    if errors:
        extra.append("<h3>Could not check (%d)</h3><table class=g>%s</table>" % (len(errors),
            "".join("<tr><td>%s<td>%s<td>%s<td style='color:#991b1b'>%s</tr>" % (
                e["isin"], E(e["name"]), E(e.get("platform", "")), E(e["error"])) for e in errors)))

    tabs = ["<button class=t data-t=side>Side by side</button>"] + [
        "<button class=t data-t=a%d>%s actions</button>" % (i, E(p)) for i, p in enumerate(P)]
    panes = ["<div class=pane id=side-p>"
             "<label><input type=checkbox id=allrows> show in-date rows too</label>"
             " &nbsp; <input id=q placeholder='filter by ISIN or fund' size=28>" + "".join(side) + "</div>"]
    panes += ["<div class=pane id=a%d-p style='display:none'>%s</div>" % (i, acts[p])
              for i, p in enumerate(P)]

    bar = ("<b>%s</b> &middot; %d of %d funds done &middot; <a href='/watchtower/report.csv'>download CSV</a>%s"
           % ("RUNNING (this page refreshes)" if st["running"] else "FINISHED", st["done"], st["total"],
              " &middot; now: " + st["current"] if st.get("current") else ""))
    css = ("body{font:14px system-ui,sans-serif;margin:28px 32px;color:#1a2b3c;background:#fff}"
           "h1{margin:0 0 6px}h2,h3{margin:22px 0 6px}.g{border-collapse:collapse;margin:10px 0}"
           ".g td,.g th{border-bottom:1px solid #ddd;padding:6px 12px;text-align:left;vertical-align:top}"
           ".g th{font-size:12px;text-transform:uppercase;color:#667}.m{color:#667;font-size:12px}"
           ".t{border:1px solid #cbd5e1;background:#f8fafc;padding:7px 14px;margin:0 4px 0 0;border-radius:6px;cursor:pointer}"
           ".t.on{background:#1e3a5f;color:#fff}#side.only tr[data-exc='0']{display:none}")
    js = ("var T=document.querySelectorAll('.t');function show(id){T.forEach(function(b){b.classList.toggle('on',b.dataset.t==id)});"
          "document.querySelectorAll('.pane').forEach(function(p){p.style.display=(p.id==id+'-p')?'block':'none'})}"
          "T.forEach(function(b){b.onclick=function(){show(b.dataset.t)}});show('side');"
          "var s=document.getElementById('side'),c=document.getElementById('allrows');"
          "function f(){s.classList.toggle('only',!c.checked);var q=document.getElementById('q').value.toLowerCase();"
          "s.querySelectorAll('tr').forEach(function(r,i){if(i==0)return;var m=!q||r.innerText.toLowerCase().indexOf(q)>-1;"
          "r.style.visibility=m?'':'collapse'})}c.onchange=f;document.getElementById('q').oninput=f;f();")
    refresh = "<meta http-equiv=refresh content=20>" if st["running"] else ""
    return ("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            "<title>Document currency report</title>" + refresh + "<style>" + css + "</style>"
            "<h1>Document currency report</h1><p class=m>Source of truth: %s &middot; generated %s</p><p>%s</p>"
            "<h2>How current are the platforms?</h2>%s<h2>Detail</h2><p>%s</p>%s%s"
            "<p class=m style='margin-top:30px'>Fidelity Adviser = adviserservices.fidelity.co.uk public fund pages."
            " Dates are the document dates shown by each platform; Fidelity factsheet dates are posting dates, treated as in date if posted within 62 days after the Dimensional factsheet date.</p><script>%s</script>"
            % (E(source_name), date.today(), bar, "".join(summ), "".join(tabs), "".join(panes),
               "".join(extra), js))
