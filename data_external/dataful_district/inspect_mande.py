import pathlib, re, sys
base=pathlib.Path(sys.argv[1])
for f in sorted(base.glob("*.js")):
    t=f.read_text(errors='ignore')
    if 'mande-server' not in t:
        continue
    print(f"\n===== {f.name} =====")
    for kw in ['mande-server','public/download','downloads/datasets','public/downloads','public/datasets']:
        ms=list(re.finditer(re.escape(kw), t))
        if not ms: continue
        print(f"-- {kw} x{len(ms)} --")
        for m in ms[:20]:
            print(t[max(0,m.start()-350):m.end()+450])
            print("---")
    # also fetch/axios patterns near download
    for kw in ['download']:
        print(f"-- download contexts in {f.name} --")
        c=0
        for m in re.finditer(kw, t, re.I):
            c+=1
            if c>20: break
            ctx=t[max(0,m.start()-250):m.end()+350]
            if 'mande' in ctx or 'fetch' in ctx or 'get' in ctx or '/' in ctx:
                print(ctx)
                print("---dl---")
