import pathlib, re
f=pathlib.Path(r"D:\SpectraSafe\data_external\dataful_district\js_discovery\3nej8h3a0wovr.js")
t=f.read_text(errors='ignore')
print("len",len(t))
for kw in ['mande-server','public/download','downloads/datasets','downloadDataset','/download','fetch','axios','\.get\(','createObjectURL','Blob','user_not_logged_in','require_subscription']:
    print(f"\n=== {kw} count={len(re.findall(kw,t,re.I))} ===")
    c=0
    for m in re.finditer(kw,t,re.I):
        c+=1
        if c>15: break
        print(t[max(0,m.start()-400):m.end()+600])
        print("\n---CTX---\n")
# also dump whole file pretty split by ;
# Save full file with markers for manual
pathlib.Path(r"D:\SpectraSafe\data_external\dataful_district\download_chunk_pretty.txt").write_text(t)
print("written pretty (raw single line)")
# Find function definitions containing csv
for m in re.finditer(r'csv', t, re.I):
    pass
