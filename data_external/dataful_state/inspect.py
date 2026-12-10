import json, pathlib, re, html, hashlib, sys
raw = pathlib.Path(sys.argv[1])
base = raw.parent
def h(p):
    d = p.read_bytes()
    return len(d), hashlib.sha256(d).hexdigest()
print("raw_path", raw)
print("raw_contents", sorted(x.name for x in raw.iterdir()) if raw.exists() else "MISSING")
for rel in ["landing.html", "probe_api/21319_metadata.json", "probe_api/terms.html"]:
    p = base / rel
    if p.exists():
        s, hh = h(p)
        print("FILE", rel, s, hh[:12], hh)
meta = json.loads((base/"probe_api/21319_metadata.json").read_text(errors="ignore"))
print("META_KEYS", sorted(meta.keys()))
for k in sorted(meta.keys()):
    if k == "schema":
        continue
    v = meta[k]
    print("META", k, "=", repr(v)[:500])
sch = meta.get("schema") or {}
print("SCHEMA_ACCESS_FREE", sch.get("isAccessibleForFree"))
print("SCHEMA_LICENSE", sch.get("license"))
print("SCHEMA_DISTRIBUTION", sch.get("distribution"))
print("SCHEMA_SAMEAS", sch.get("sameAs"))
try:
    cols = sch["mainEntity"]["csvw:tableSchema"]["csvw:columns"]
    for c in cols:
        cells = c.get("csvw:cells", [])
        print("JSONLD_COL", c.get("csvw:name"), c.get("csvw:datatype"), "cells", len(cells), [x.get("csvw:value") for x in cells])
except Exception as e:
    print("JSONLD_ERR", e)
t = (base/"landing.html").read_text(errors="ignore")
tables = re.findall(r"<table.*?</table>", t, re.S)
print("LANDING_TABLES", len(tables))
for ti, tb in enumerate(tables):
    rows = re.findall(r"<tr.*?</tr>", tb, re.S)
    print("TABLE", ti, "rows_incl_header", len(rows))
    for r in rows[:18]:
        cells = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", r, re.S)
        cells = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", c))).strip() for c in cells]
        print(" ROW", cells)
terms_p = base/"probe_api/terms.html"
if terms_p.exists():
    terms = terms_p.read_text(errors="ignore")
    txt = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<script.*?</script>", " ", terms, flags=re.S))))
    print("TERMS_LEN", len(txt))
    for kw in ["license", "licence", "subscription", "download"]:
        for m in list(re.finditer(kw, txt, re.I))[:4]:
            print("TERMCTX", kw, txt[max(0, m.start()-140):m.start()+260])
