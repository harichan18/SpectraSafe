import pathlib, subprocess, re, sys
base = pathlib.Path(r"D:\SpectraSafe\data_external\dataful_state")
lst = (base/"js_list.txt").read_text().splitlines()
outdir = base/"probe_js"
outdir.mkdir(exist_ok=True)
for p in lst:
    p=p.strip()
    if not p: continue
    name = p.replace("/","_")
    out = outdir/name
    if out.exists() and out.stat().st_size>0: continue
    subprocess.run(["curl","-L","-s",f"https://dataful.in{p}","-o",str(out)], check=False)
    print(name, out.stat().st_size if out.exists() else -1)
print("done")
# search
for f in sorted(outdir.glob("*.js")):
    t=f.read_text(errors="ignore")
    if "download" in t.lower() or "/api" in t or "mande" in t.lower():
        print("\n===",f.name,len(t))
        for m in re.finditer(r".{0,100}(download|/api/|mande|factly\.in).{0,120}",t,re.I):
            print(m.group(0).replace("\n"," ")[:260])
            # limit
        # counter manual break after many handled by output truncation
