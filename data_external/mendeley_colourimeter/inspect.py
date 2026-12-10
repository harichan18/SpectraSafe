import sys, os, csv, hashlib, json, collections, zipfile, struct
raw = sys.argv[1]
out_path = os.path.join(os.path.dirname(raw.rstrip("/\\")), "manifest.json")

def sha12(p):
    h=hashlib.sha256()
    with open(p,"rb") as f:
        for chunk in iter(lambda:f.read(1024*1024), b""):
            h.update(chunk)
    return h.hexdigest()

def jpeg_dims(p):
    # stdlib JPEG SOF parsing
    try:
        with open(p,"rb") as f:
            data=f.read(200000)
        if data[:2]!=b"\xff\xd8":
            return None
        i=2
        while i < len(data)-9:
            if data[i]!=0xFF:
                i+=1; continue
            marker=data[i+1]
            if marker in (0xC0,0xC1,0xC2):
                h=struct.unpack(">H", data[i+5:i+7])[0]
                w=struct.unpack(">H", data[i+7:i+9])[0]
                return (w,h)
            if marker in (0xD8,0x01) or 0xD0<=marker<=0xD7:
                i+=2; continue
            length=struct.unpack(">H", data[i+2:i+4])[0]
            i+=2+length
    except Exception as e:
        return str(e)
    return None

files_info=[]
dir_entries=sorted(os.listdir(raw))
for name in dir_entries:
    p=os.path.join(raw,name)
    if not os.path.isfile(p): continue
    size=os.path.getsize(p)
    digest=sha12(p)
    ext=os.path.splitext(name)[1].lower()
    kind="other"
    detail=""
    if ext==".csv":
        kind="csv"
    elif ext in (".jpg",".jpeg"):
        kind="image/jpeg"
    elif ext==".docx":
        kind="docx"
    files_info.append({"name":name,"size":size,"sha256":digest,"kind":kind})

# CSV inspection (stdlib csv)
csv_schemas={}
for name in dir_entries:
    if not name.lower().endswith(".csv"): continue
    p=os.path.join(raw,name)
    with open(p, newline="", encoding="utf-8-sig") as f:
        reader=csv.reader(f)
        header=next(reader)
        rows=list(reader)
    ncols=len(header)
    missing=[0]*ncols
    distinct=[set() for _ in range(ncols)]
    # types per col sample first col distinct etc; collect for label-like cols only to save mem for wide
    for r in rows:
        if len(r)<ncols:
            r=r+[""]*(ncols-len(r))
        for i,v in enumerate(r[:ncols]):
            if v=="" or v is None:
                missing[i]+=1
            if len(distinct[i])<600:
                distinct[i].add(v)
    # inferred numeric count on first 200 rows
    numeric=[]
    for i in range(ncols):
        vals=[r[i] for r in rows[:200] if i<len(r) and r[i]!=""]
        def isnum(x):
            try: float(x); return True
            except: return False
        numeric.append(all(isnum(v) for v in vals) if vals else False)
    label_cols={}
    for i,h in enumerate(header):
        if h.lower() in ("sample_id","target","label","class","adulteration","level") or len(distinct[i])<=20:
            label_cols[h]=sorted(list(distinct[i]))[:60]
    csv_schemas[name]={
        "rows":len(rows),"cols":ncols,"header_first20":header[:20],"header_last10":header[-10:],
        "header_all_if_le60": header if ncols<=60 else None,
        "missing_total":sum(missing),"missing_by_col_nonzero":{header[i]:missing[i] for i in range(ncols) if missing[i]},
        "numeric_cols_first20":sum(1 for x in numeric if x),
        "label_like_distinct":label_cols,
        "first_row_sample": rows[0][:8] if rows else [],
        "last_row_sample": rows[-1][:8] if rows else [],
    }
    print(f"CSV {name}: rows={len(rows)} cols={ncols} missing_total={sum(missing)}")
    print(" header[:15]=",header[:15])
    if ncols>15: print(" header[-5:]=",header[-5:])
    print(" label_like=",label_cols)

# Images
jpgs=[n for n in dir_entries if n.lower().endswith(".jpg")]
dims_counter=collections.Counter()
bad=[]
for n in jpgs:
    d=jpeg_dims(os.path.join(raw,n))
    dims_counter[str(d)]+=1
    if d is None: bad.append(n)
print(f"JPG count={len(jpgs)} dims={dict(dims_counter)} bad={bad[:5]}")
prefix=collections.Counter(n.split("S")[0] for n in jpgs)
print("JPG prefixes", sorted(prefix.items()))

# README docx
readme_text=""
rp=os.path.join(raw,"README.docx")
if os.path.exists(rp):
    try:
        z=zipfile.ZipFile(rp)
        xml=z.read("word/document.xml").decode("utf-8",errors="ignore")
        import re
        texts=re.findall(r"<w:t[^>]*>([^<]+)</w:t>", xml)
        readme_text=" ".join(texts)
        # paragraph breaks approx lost
        print("README docx text[:4000]:", readme_text[:4000])
    except Exception as e:
        print("README error", e)

manifest={"files":files_info,"csv_schemas":csv_schemas,"jpg_count":len(jpgs),"jpg_dims":dict(dims_counter),"jpg_prefixes":dict(sorted(prefix.items())),"readme_text":readme_text}
with open(out_path,"w",encoding="utf-8") as f:
    json.dump(manifest,f,indent=1)
print("manifest written", out_path, "nfiles", len(files_info))
# verify sizes vs api
api=json.load(open(os.path.join(os.path.dirname(raw.rstrip("/\\")),"public_api.json"),encoding="utf-8"))
exp={f["filename"]:f["size"] for f in api["files"]}
mismatch=[(fi["name"],fi["size"],exp.get(fi["name"])) for fi in files_info if exp.get(fi["name"])!=fi["size"]]
print("size_mismatch_vs_api:", mismatch[:20], "count", len(mismatch))
print("missing_vs_api:", sorted(set(exp)-set(x['name'] for x in files_info))[:20])
print("extra_vs_api:", sorted(set(x['name'] for x in files_info)-set(exp))[:20])
