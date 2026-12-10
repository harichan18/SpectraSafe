import json, sys, pathlib, collections
p=pathlib.Path(sys.argv[1])
d=json.load(open(p,encoding='utf-8'))
files=d['files']
print("method:", d.get('method'))
print("size top:", d.get('size'))
print("contributors:", d.get('contributors'))
byname=collections.Counter()
byext=collections.Counter()
bytype=collections.Counter()
bysha=collections.Counter()
total_by_name={}
folders=collections.Counter()
for f in files:
    byname[f['filename']]+=1
    ext=pathlib.Path(f['filename']).suffix.lower() or '(none)'
    byext[ext]+=1
    cd=f.get('content_details') or {}
    bytype[cd.get('content_type')]+=1
    bysha[cd.get('sha256_hash')]+=1
    folders[f.get('folder_id')]+=1
    total_by_name[f['filename']]=total_by_name.get(f['filename'],0)+(f.get('size') or cd.get('size') or 0)
print("\nBY EXT", byext)
print("\nBY TYPE", bytype)
print("\nBY NAME top 100")
for k,v in byname.most_common(200):
    print(v,k,total_by_name[k])
print("\nunique sha:", len(bysha))
print("unique sha duplicates:", sum(1 for k,v in bysha.items() if v>1))
print("folders:", len(folders), folders.most_common(10))
print("\nunique filenames:", len(byname))
# distinct folder ids? maybe structure lost? check any other fields
print("\nfirst file keys", files[0].keys())
# print files that are not exe
print("\nNON-EXE samples")
shown=0
for f in files:
    if not f['filename'].endswith('.exe'):
        print(f['filename'], f.get('size'), f.get('folder_id'), f['id'], (f.get('content_details') or {}).get('download_url'))
        shown+=1
        if shown>60: break
print("\nALL unique names sorted")
for k in sorted(byname):
    print(byname[k], k)
