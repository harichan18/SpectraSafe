import re, pathlib, json, sys
p=pathlib.Path(sys.argv[1])
t=p.read_text(errors='ignore')
# find script ld+json
for m in re.finditer(r'<script type="application/ld\+json">(.*?)</script>', t, re.S):
    print("LDJSON:", m.group(1)[:6000])
    print("---END LD---")
# Find all contexts around 7298, file_size, download_count, temporal etc, deduplicate
seen=set()
for kw in ['7298','1124510','file_size','temporal_coverage','"license"','Custom license','data_standard','profiling','citation','dataset_id','"id":21156']:
    print(f"\n=== {kw} ===")
    c=0
    for m in re.finditer(re.escape(kw), t):
        c+=1
        if c>6: break
        s=max(0,m.start()-600); e=min(len(t), m.end()+800)
        snippet=t[s:e]
        if snippet[:100] in seen: continue
        seen.add(snippet[:100])
        print(snippet.replace('\\n','\n')[:1400])
        print('---CTX---')
    print(f"total {t.count(kw)}")

# Try decode RSC pushes: self.__next_f.push([1,"..."])
pushes=re.findall(r'self\.__next_f\.push\(\[1,"((?:\\.|[^"\\])*)"\]\)', t)
print(f"\nRSC pushes found: {len(pushes)}")
full=""
for push in pushes:
    try:
        decoded=json.loads('"'+push+'"')
        full+=decoded+"\n"
    except Exception as ex:
        print("decode fail", ex)
pathlib.Path(r"D:\SpectraSafe\data_external\dataful_district\rsc_decoded.txt").write_text(full, errors='ignore')
print(f"decoded len {len(full)} written rsc_decoded.txt")
for kw in ['download','Download','csv','CSV','xlsx','api','21156','7298','licen','Custom','terms-and','file_size','preview','sample']:
    print(f"{kw} in decoded: {full.lower().count(kw.lower())}")
    # contexts max 8
    cnt=0
    for m in re.finditer(re.escape(kw), full, re.I):
        cnt+=1
        if cnt>8: break
        print(" ", full[max(0,m.start()-200):m.end()+250].replace('\n',' ')[:500])
    print()
