"""Watchtower - Fidelity Adviser Solutions documents reader (POC).
Reads the 'Charges and key documents' table on
  https://adviserservices.fidelity.co.uk/factsheet/?id=<ISIN>&idType=isin
Rows look like:  <Document name> | <Date> | <Download>
Parsing is separate from fetching so it can be tested offline."""
import re
from datetime import datetime
from watchtower_morningstar import UA, _BLOCK, _BLOCK_HOSTS

# (text found in the row name, lower-case) -> Watchtower doc type. Order matters.
LABELS = [
    ("key information document", "KIID"),
    ("key investor information", "KIID"),
    ("factsheet", "FACTSHEET"),
    ("fact sheet", "FACTSHEET"),
    ("semi-annual", "REPORT_INTERIM"),
    ("interim report", "REPORT_INTERIM"),
    ("annual report", "REPORT_ANNUAL"),
]
_DATE = re.compile(r"(\d{1,2})\s+([A-Za-z]{3,9})\.?\s+(\d{4})")


def _parse(d, m, y):
    m = m.replace("Sept", "Sep")[:3]
    try:
        return datetime.strptime("%s %s %s" % (d, m, y), "%d %b %Y").date()
    except ValueError:
        return None


def _doc_type(label):
    low = label.lower()
    for key, dtype in LABELS:
        if key in low:
            return dtype
    return None


def parse_documents_text(text):
    """Visible page text -> {doc_type: date}. Works with one cell per line or
    tab-separated rows: a row = a cell naming a document, then the first date
    found in the next few cells."""
    cells = [c.strip() for c in re.split(r"[\n\t]+", text) if c.strip()]
    out = {}
    for i, c in enumerate(cells):
        dtype = _doc_type(c) if len(c) < 80 else None
        if not dtype or dtype in out:
            continue
        for nxt in [c] + cells[i + 1:i + 4]:
            m = _DATE.search(nxt)
            if m:
                d = _parse(*m.groups())
                if d:
                    out[dtype] = d
                break
    return out


class NotListed(Exception):
    """The platform has no fund page for this ISIN (a normal answer, not an error)."""


def _urls(isin):
    base = ("https://adviserservices.fidelity.co.uk/factsheet/?id=%s&idType=isin"
            "&marketCode=&idCurrencyid=&idCurrencyId=")
    return [base % isin, base % (isin + "GBP")]   # some classes are keyed ISIN+currency


def fetch_documents(isin, timeout_ms=45000):
    from playwright.sync_api import sync_playwright
    last = None
    unlisted_hits = 0
    with sync_playwright() as p:
        br = p.chromium.launch(headless=True, args=[
            "--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu",
            "--disable-extensions", "--disable-blink-features=AutomationControlled"])
        try:
            ctx = br.new_context(
                user_agent=UA, locale="en-GB", timezone_id="Europe/London",
                viewport={"width": 1366, "height": 900},
                extra_http_headers={"Accept-Language": "en-GB,en;q=0.9"})
            ctx.add_init_script(
                "Object.defineProperty(navigator,'webdriver',{get:()=>undefined})")
            pg = ctx.new_page()

            def gate(route):
                r = route.request
                if r.resource_type in _BLOCK or any(h in r.url for h in _BLOCK_HOSTS):
                    return route.abort()
                return route.continue_()
            pg.route("**/*", gate)
            for url in _urls(isin):
                pg.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                try:
                    pg.wait_for_selector("text=Charges and key documents", timeout=timeout_ms,
                                         state="attached")
                except Exception:
                    last = "page not seen. url=%s | title=%s" % (pg.url, pg.title())
                    unlisted_hits += 1
                    continue
                docs, tries = {}, 0
                while not docs and tries < 8:        # ~20s: open section, re-read
                    tries += 1
                    # The section is a collapsed accordion ("Charges and key documents  Open").
                    # Try the ways a toggle can be built until the table appears.
                    strategies = [
                        lambda: pg.locator(
                            "xpath=(//*[starts-with(normalize-space(.),'Charges and key documents')]"
                            "[not(.//*[starts-with(normalize-space(.),'Charges and key documents')])]"
                            "/following::*[self::button or @role='button'])[1]").click(timeout=2500),
                        lambda: pg.evaluate("""() => {
                            const h=[...document.querySelectorAll('*')].find(e=>e.children.length===0
                              && e.textContent.trim().startsWith('Charges and key documents'));
                            if(!h) return false;
                            let n=h; for(let i=0;i<5&&n;i++){
                              const b=n.matches&&n.matches('button,[role=button],summary')?n:n.querySelector&&n.querySelector('button,[role=button],summary');
                              if(b){b.click();return true;} n=n.parentElement;}
                            h.click(); return true;}"""),
                        lambda: pg.get_by_role("button", name=re.compile(
                            "Charges and key documents", re.I)).first.click(timeout=2500),
                        lambda: pg.locator(
                            "xpath=//*[normalize-space(text())='Charges and key documents']"
                            "/ancestor::*[.//button][1]//button").first.click(timeout=2500),
                        lambda: pg.locator("[aria-controls], [aria-expanded='false']").filter(
                            has_text=re.compile("Charges and key documents", re.I)
                        ).first.click(timeout=2500),
                        lambda: pg.locator("text=Charges and key documents").first.click(timeout=2500),
                    ]
                    if not parse_documents_text(pg.inner_text("body")):
                        try:
                            strategies[(tries - 1) % len(strategies)]()
                        except Exception:
                            pass
                    pg.wait_for_timeout(2500)
                    body = pg.inner_text("body")
                    docs = parse_documents_text(body)
                    if not docs and tries >= 3 and "Document name" in body:
                        return {}              # table is there but empty: no documents held
                if docs:
                    return docs
                try:
                    body = " ".join(pg.inner_text("body").split())
                    i = body.rfind("Charges and key documents")
                    snip = body[max(0, i - 100):i + 500]
                except Exception:
                    snip = "(no body text)"
                try:
                    btns = pg.evaluate("() => [...document.querySelectorAll('button,[role=button],summary')]"
                                       ".slice(0,40).map(b=>(b.innerText||b.getAttribute('aria-label')||'?').trim()"
                                       ".slice(0,25)+'['+(b.getAttribute('aria-expanded')||'')+']')")
                except Exception:
                    btns = "?"
                last = "v3 no documents read for %s | title=%s | buttons=%s | near section: %s" % (
                    url, pg.title(), btns, snip)
            if unlisted_hits == len(_urls(isin)):
                raise NotListed("no fund page on Fidelity Adviser for this ISIN")
            raise RuntimeError(last or "no page")
        finally:
            br.close()


if __name__ == "__main__":
    sample = """Documents
Document name
Date
Download
Key Information Document / Technical Guide (pdf)
18 Feb 2026
Fund Provider FactSheet (pdf)
21 Oct 2026
Annual Report (pdf)
30 Sept 2025
Interim Report (pdf)
31 May 2026"""
    for k, v in parse_documents_text(sample).items():
        print(k, v)
    print(parse_documents_text("Key Information Document\t18 Feb 2026\nAnnual Report (pdf)\t30 Sept 2025"))
