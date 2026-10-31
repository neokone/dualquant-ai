#!/usr/bin/env bash
# Download the Tokyo recordings of the prerelease "tokyo-l2" (tokyo_export.yml) into
# data/external/<venue>/<session>/, checking each archive against its SHA256SUMS file.
# Only "__v2" assets (with MEXC snapshots); for a session still recording, the latest
# "__upto<time>" copy replaces any earlier one. Each archive is unpacked in a new directory.
# Usage: bash scripts/fetch_tokyo_l2.sh [venue ...]   (default: mexc_spot binance_spot okx_spot)
set -euo pipefail
cd "$(dirname "$0")/.."
REPO=neokone/dualquant-ai
venues=("${@:-mexc_spot binance_spot okx_spot}")
read -r -a venues <<<"${venues[*]}"
tmp=$(mktemp -d)
gh api "repos/$REPO/releases/tags/tokyo-l2" --jq '.assets[] | "\(.id) \(.name)"' >"$tmp/assets"
for v in "${venues[@]}"; do
  # per session: the finished archive if there is one, else the newest "__upto" copy
  grep -E " ${v}__[^ ]+__v2(__upto[0-9T]+)?\.tar\.xz$" "$tmp/assets" | sort -k2 |
    awk '{split($2, p, "__"); if ($2 ~ /__upto/) { if (!(p[2] in done)) last[p[2]] = $0 }
          else { last[p[2]] = $0; done[p[2]] = 1 } } END {for (s in last) print last[s]}' |
    while read -r id name; do
      sums=$(grep -E " SHA256SUMS-${name%.tar.xz}$" "$tmp/assets" | cut -d' ' -f1)
      session=${name#"${v}__"}; session=${session%%__*}
      dest="data/external/$v/$session"
      stamp="$dest/.fetched"
      [ -f "$stamp" ] && [ "$(cat "$stamp")" = "$name" ] && continue
      gh api "repos/$REPO/releases/assets/$id" -H "Accept: application/octet-stream" >"$tmp/$name"
      gh api "repos/$REPO/releases/assets/$sums" -H "Accept: application/octet-stream" >"$tmp/sums"
      (cd "$tmp" && sha256sum -c sums >/dev/null)
      rm -rf "$dest" && mkdir -p "$dest"
      tar -C "$dest" -xJf "$tmp/$name"
      echo "$name" >"$stamp"
      echo "$v $session <- $name"
      rm -f "$tmp/$name"
    done
done
rm -rf "$tmp"
