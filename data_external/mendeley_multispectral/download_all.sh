#!/usr/bin/env bash
set -u
UA="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
REF="https://data.mendeley.com/datasets/b7cwddkcjm/3"
LIST="/d/SpectraSafe/data_external/mendeley_multispectral/download_list.tsv"
RAW="/d/SpectraSafe/data_external/mendeley_multispectral/raw"
mkdir -p "$RAW"
ok=0; fail=0; skip=0
> /d/SpectraSafe/data_external/mendeley_multispectral/download_log.txt
while IFS=$'\t' read -r folder filename url fid sha sz; do
  destdir="$RAW/$folder"
  mkdir -p "$destdir"
  dest="$destdir/$filename"
  if [ -f "$dest" ]; then
    actual=$(stat -c%s "$dest" 2>/dev/null || echo 0)
    if [ "$actual" = "$sz" ]; then skip=$((skip+1)); continue; fi
  fi
  code=$(curl -L -s --retry 3 --retry-delay 2 -A "$UA" -e "$REF" -w "%{http_code}" -o "$dest" "$url")
  actual=$(stat -c%s "$dest" 2>/dev/null || echo 0)
  if [ "$code" = "200" ] && [ "$actual" = "$sz" ]; then
    ok=$((ok+1)); echo "OK $code $actual $folder/$filename" >> /d/SpectraSafe/data_external/mendeley_multispectral/download_log.txt
  else
    fail=$((fail+1)); echo "FAIL $code actual=$actual expected=$sz $folder/$filename $url" >> /d/SpectraSafe/data_external/mendeley_multispectral/download_log.txt
    # retry once after pause if 403/cloudflare
    if [ "$code" != "200" ]; then
      sleep 3
      code=$(curl -L -s --retry 3 --retry-delay 2 -A "$UA" -e "$REF" -w "%{http_code}" -o "$dest" "$url")
      actual=$(stat -c%s "$dest" 2>/dev/null || echo 0)
      if [ "$code" = "200" ] && [ "$actual" = "$sz" ]; then ok=$((ok+1)); fail=$((fail-1)); echo "OK-RETRY $code $actual $folder/$filename" >> /d/SpectraSafe/data_external/mendeley_multispectral/download_log.txt; fi
    fi
  fi
  # progress every file to stdout occasionally handled by caller tail
  total=$((ok+fail+skip))
  if [ $((total % 100)) -eq 0 ]; then echo "progress total_attempted=$total ok=$ok fail=$fail skip=$skip"; fi
done < "$LIST"
echo "DONE ok=$ok fail=$fail skip=$skip"
