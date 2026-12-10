import json, sys, pathlib
p = pathlib.Path(sys.argv[1])
d = json.load(open(p, encoding='utf-8'))
print("top keys:", list(d.keys()))
def show(k):
    print(k, "=", json.dumps(d.get(k), indent=2)[:4000])
for k in ["id","doi","name","description","version","data_licence","licence","size","available","publish_date"]:
    if k in d:
        show(k)
# files
files = d.get("files") or d.get("dataset_files") or []
print("files key candidates:", [k for k in d.keys() if 'file' in k.lower()])
if isinstance(files, list):
    print("n files:", len(files))
    for f in files[:20]:
        print(json.dumps(f, indent=2)[:3000])
        print("---")
else:
    print(type(files), str(files)[:2000])
# search any nested download_url
import re
txt = p.read_text(encoding='utf-8', errors='ignore')
urls = sorted(set(re.findall(r'https?://[^"\s]+(?:download[^"\s]*|\.zip[^"\s]*|public-files[^"\s]*)', txt)))
print("download-like urls count", len(urls))
for u in urls[:50]:
    print(u[:500])
