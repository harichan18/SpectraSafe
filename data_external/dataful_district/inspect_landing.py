import re, pathlib, json, sys, collections, html
path = pathlib.Path(sys.argv[1] if len(sys.argv)>1 else r"D:\SpectraSafe\data_external\dataful_district\landing.html")
t = path.read_text(errors='ignore')
print(f"len={len(t)}")
# stripped text rough
# find RSC / json blobs
# Search patterns limited
patterns = [r'\.csv', r'\.xlsx', r'\.xls\b', r'download', r'api/', r'/api', r'licen[cs]e', r'doi', r'10\.\d{4,9}/[^\s"\'<]+', r'https?://[^\s"\'<>]+\.(?:csv|xlsx|xls|json|zip)', r'"[^"]*(?:csv|xlsx|download)[^"]*"']
for pat in patterns:
    ms = list(re.finditer(pat, t, re.I))
    print(f"\nPATTERN {pat} count={len(ms)}")
    for m in ms[:25]:
        s=max(0,m.start()-150); e=min(len(t), m.end()+200)
        print(repr(t[s:e].replace('\n',' ')[:380]))

print("\n=== URLs ===")
urls=sorted(set(re.findall(r'https?://[^\s"\'<>\\]+', t)))
for u in urls:
    print(u[:500])

print("\n=== buybox / download section text ===")
# extract aside
m=re.search(r'<aside.*?>(.*?)</aside>', t, re.S|re.I)
if m:
    frag=m.group(1)
    txt=re.sub(r'<[^>]+>',' ',frag)
    txt=html.unescape(txt)
    txt=re.sub(r'\s+',' ',txt)
    print(txt[:3000])
    print("\n---aside hrefs/buttons---")
    print(re.findall(r'(?:href|data-[a-z-]+)=\"[^\"]*\"', frag)[:50])
    print(frag[:4000])

print("\n=== tables ===")
tables=re.findall(r'<table.*?</table>', t, re.S|re.I)
print(f"table count {len(tables)}")
for i,tb in enumerate(tables):
    rows=re.findall(r'<tr.*?</tr>', tb, re.S|re.I)
    print(f"TABLE {i} rows={len(rows)} len={len(tb)}")
    for r in rows[:15]:
        cells=re.findall(r'<t[dh][^>]*>(.*?)</t[dh]>', r, re.S|re.I)
        cells=[html.unescape(re.sub(r'\s+',' ',re.sub(r'<[^>]+>',' ',c))).strip() for c in cells]
        print(cells)
    if len(rows)>15:
        print("... last 3")
        for r in rows[-3:]:
            cells=re.findall(r'<t[dh][^>]*>(.*?)</t[dh]>', r, re.S|re.I)
            cells=[html.unescape(re.sub(r'\s+',' ',re.sub(r'<[^>]+>',' ',c))).strip() for c in cells]
            print(cells)

print("\n=== visible text around Dataset details / licence ===")
txt=re.sub(r'<script.*?</script>',' ',t,flags=re.S|re.I)
txt=re.sub(r'<style.*?</style>',' ',txt,flags=re.S|re.I)
txt2=html.unescape(re.sub(r'\s+',' ',re.sub(r'<[^>]+>',' ',txt)))
for kw in ['Licence','License','DOI','Download','CSV','XLSX','JSON','Updated','Source','Organisation','Sector','State','District','Season','Kharif','Area','Production','Yield','Sample from']:
    idx=txt2.lower().find(kw.lower())
    while idx!=-1:
        print(f"{kw} @ {idx}: {txt2[max(0,idx-120):idx+350]}")
        idx=txt2.lower().find(kw.lower(), idx+len(kw))
        # only first 3 per kw via break counter hack: use count
        # to avoid flood, break after 3 handled below manually - simple: break after printing first 3 by tracking
        break

# fuller: print first occurrences with counting
print("\n=== all licence contexts (max 10) ===")
for i,m in enumerate(re.finditer(r'licen[cs]e', txt2, re.I)):
    if i>=10: break
    print(txt2[max(0,m.start()-200):m.start()+300])
    print('---')
print("\n=== all Download contexts (max 15) ===")
for i,m in enumerate(re.finditer(r'download', txt2, re.I)):
    if i>=15: break
    print(txt2[max(0,m.start()-200):m.start()+300])
    print('---')
