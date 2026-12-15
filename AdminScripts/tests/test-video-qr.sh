#!/usr/bin/env bash
# Requires TeX Live, Poppler, MuPDF, and the Python packages pillow and zxing-cpp.
set -euo pipefail
test_directory=$(cd -- "$(dirname -- "$0")" && pwd)
repository_root=$(cd -- "$test_directory/../.." && pwd)
python3 -c 'from PIL import Image; import zxingcpp'
fixture=$(mktemp -d)
trap 'rm -rf -- "$fixture"' EXIT
mkdir "$fixture/Book"
ln -s "$repository_root/Config" "$fixture/Config"
ln -s "$repository_root/Book/cover" "$fixture/Book/cover"
ln -s "$repository_root/Book/biblio" "$fixture/Book/biblio"
cp "$test_directory/fixtures/video-qr.tex" "$fixture/Book/"
cd "$fixture/Book"

build_case() {
  local job=$1 definitions=$2 pass
  for pass in 1 2 3; do
    pdflatex -interaction=nonstopmode -halt-on-error -jobname="$job" \
      "$definitions\input{video-qr.tex}" > "$job-$pass.out" || {
      tail -n 40 "$job-$pass.out" >&2
      return 1
    }
    if [[ $pass == 2 && -f $job.vdo ]]; then
      cp "$job.vdo" "$job-previous.vdo"
    fi
  done
  if [[ -f $job.vdo ]]; then
    cmp "$job-previous.vdo" "$job.vdo"
  fi
  pdftoppm -r 180 -png "$job.pdf" "$job"
  mutool show "$job.pdf" grep > "$job-objects.txt"
}

build_case standard ''
build_case framed '\def\TestStyle{framed}\def\TestLanguage{english}'
build_case no-list '\def\TestVideoList{false}'
build_case missing '\def\TestMissingQR{1}'

if pdflatex -interaction=nonstopmode -halt-on-error -jobname=invalid \
  '\def\TestInvalidQR{1}\input{video-qr.tex}' > invalid-build.txt; then
  echo 'Invalid QR mode unexpectedly accepted' >&2
  exit 1
fi
rg -Fq "Unknown video QR mode 'wrong'" invalid.log
if pdflatex -interaction=nonstopmode -halt-on-error -jobname=invalid-url \
  '\def\TestInvalidURLQR{1}\input{video-qr.tex}' > invalid-url-build.txt; then
  echo 'Video-list QR mode unexpectedly accepted for a general URL' >&2
  exit 1
fi
rg -Fq "Unknown URL QR mode 'list'" invalid-url.log

python3 - <<'PY'
from pathlib import Path
import re
from PIL import Image
import zxingcpp

youtube = 'https://youtu.be/9xXuasS8B3M'
long_url = 'https://example.org/long_path?first=a%20b&second=c%2Fd#chapter'
list_url = 'https://example.org/list'
even_url = 'https://example.org/even'
odd_doc = 'https://example.org/docs?search=a%20b&lang=en#guide'
even_doc = 'https://example.org/docs/even'
general_urls = {odd_doc, even_doc, 'https://example.org/documentation', 'https://example.org/downloads'}
expected_urls = general_urls | {youtube, long_url, list_url, even_url,
                 'https://example.org/plain', 'https://example.org/none'}

for job in ('standard', 'framed', 'no-list', 'missing'):
    objects = Path(f'{job}-objects.txt').read_text()
    urls = set(re.findall(r'/URI\(([^)]+)\)', objects))
    assert urls == expected_urls, (job, urls)
    if job != 'no-list':
        entries = Path(f'{job}.vdo').read_text()
        assert len(entries.splitlines()) == 6, (job, entries)
        assert all(url not in entries and url.encode().hex().upper() not in entries
                   for url in general_urls), (job, entries)
    pages = []
    for path in sorted(Path('.').glob(f'{job}-*.png')):
        with Image.open(path) as image:
            codes = zxingcpp.read_barcodes(image)
            pages.append({code.text: code.position.top_left.x / image.width for code in codes})
    odd_codes = {youtube, long_url, odd_doc}
    even_codes = {even_url, even_doc}
    expected_pages = ([{long_url, list_url}, set(), odd_codes, even_codes]
                      if job in ('standard', 'framed') else
                      [odd_codes, even_codes] if job == 'no-list' else [set()] * 4)
    assert list(map(set, pages)) == expected_pages, (job, pages)
    if job != 'missing':
        assert all(x > .87 for x in pages[-2].values()), (job, 'odd margin', pages)
        assert all(x < .12 for x in pages[-1].values()), (job, 'even margin', pages)
    log = Path(f'{job}.log').read_text()
    warnings = log.count('QR omitted:')
    assert warnings == (1 if job == 'missing' else 0), (job, warnings)
    for name, mm in (('marginparwidth', 22), ('marginparsep', 1.5)):
        match = re.search(rf'\\{name}=([\d.]+)pt', log)
        assert match and abs(float(match[1]) - mm * 72.27 / 25.4) < .01, (job, name)
    assert 'Overfull' not in log, job
    print(f'PASS: {job} video and URL links and QR placement')
PY
