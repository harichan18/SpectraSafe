import json, sys, pathlib
api = pathlib.Path(sys.argv[1])
out = pathlib.Path(sys.argv[2])
d = json.load(open(api, encoding='utf-8'))
lines=[]
for f in d['files']:
    cd=f.get('content_details') or {}
    lines.append("\t".join([f.get('folder_id',''), f['filename'], cd.get('download_url',''), f['id'], cd.get('sha256_hash',''), str(f.get('size') or cd.get('size') or '')]))
out.write_text("\n".join(lines)+"\n", encoding='utf-8')
print(f"wrote {len(lines)} to {out}")
# folder map: list folders sorted
import collections
folders=collections.Counter(f['folder_id'] for f in d['files'])
print("folders", len(folders))
for fid,c in sorted(folders.items(), key=lambda x:-x[1])[:5]:
    print(fid,c)
