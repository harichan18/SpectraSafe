import pathlib, re, sys
base=pathlib.Path(sys.argv[1])
for f in sorted(base.glob("*.js")):
    t=f.read_text(errors='ignore')
    hits=[]
    for kw in ['download','/datasets/','api','PARQUET','XLSX','format','21156','52017']:
        hits.append((kw, t.lower().count(kw.lower())))
    if any(v for k,v in hits if k in ('download','PARQUET','21156','52017')):
        print(f"\n== {f.name} size={len(t)} hits={hits} ==")
        for kw in ['download','PARQUET','52017']:
            c=0
            for m in re.finditer(re.escape(kw), t, re.I):
                c+=1
                if c>12: break
                print(f"[{kw}] ...{t[max(0,m.start()-250):m.end()+350]}...")
                print('---')
print("\n=== URL-like strings containing api/dataset/download/fetch ===")
all_urls=set()
for f in sorted(base.glob("*.js")):
    t=f.read_text(errors='ignore')
    for m in re.finditer(r'["\'`](https?://[^"\'`\s]+|/[^"\'`\s]*(?:api|dataset|download)[^"\'`\s]*)["\'`]', t, re.I):
        all_urls.add(m.group(1)[:400])
    # also template literals with ${
    for m in re.finditer(r'["\'`]([^"\'`]{0,120}(?:api|download)[^"\'`]{0,200})["\'`]', t, re.I):
        s=m.group(1)
        if len(s)<250:
            all_urls.add(s)
for u in sorted(all_urls):
    print(u)
