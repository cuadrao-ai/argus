#!/usr/bin/env bash
# Download the public registry files for parse-only CI and the Render job.
set -euo pipefail

user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'

fetch() {
  local code
  if ! curl -sS -L --max-time 180 \
    -A "$user_agent" \
    -H 'Accept: */*' \
    -H 'Accept-Language: es-DO' \
    -H 'Referer: https://dgii.gov.do/herramientas/consultas/Paginas/RNC.aspx' \
    -o "$2" \
    -w 'http_code=%{http_code}\ncontent_type=%{content_type}\nsize_download=%{size_download}\ntime_total=%{time_total}\n' \
    "$1" | tee download.txt; then
    echo "download failed: $2"
    return 1
  fi
  code="$(sed -n 's/^http_code=//p' download.txt)"
  if [ "$code" != "200" ]; then
    echo "download failed: $2"
    return 1
  fi
}

download() {
  fetch 'https://dgii.gov.do/app/WebApps/Consultas/RNC/RNC_CONTRIBUYENTES.zip' rnc-csv.zip
  if ! fetch 'https://dgii.gov.do/app/WebApps/Consultas/RNC/DGII_RNC.zip' rnc-txt.zip; then
    rm -f rnc-txt.zip
    echo "trade names unavailable: the load goes on and previous names stay"
  fi
}

if [ "$#" != "1" ] || [ "$1" != "download" ]; then
  echo "usage: $0 download (only downloads; run refresh-dgii-registry on Render to load)" >&2
  exit 2
fi
download
