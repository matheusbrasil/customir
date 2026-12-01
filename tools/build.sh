#!/usr/bin/env bash
# Build CUSTOMIR1..3 with the StompHacks pipeline, in an isolated copy under C:/tmp (TI lnk6x breaks on paths with
# spaces). Reads the StompHacks checkout and its .venv read-only; the checkout itself is never modified.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
# Local settings (not in git): tools/local.env may set STOMPHACKS and ZOOM_TI_CGT.
if [ -f "$here/tools/local.env" ]; then . "$here/tools/local.env"; fi
src="${STOMPHACKS:?set STOMPHACKS to a StompHacks checkout that has a .venv (see README)}"
export ZOOM_TI_CGT="${ZOOM_TI_CGT:?set ZOOM_TI_CGT to the TI C6000 code generation tools 8.5.0 folder}"
tmp="/c/tmp/customir-build-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$tmp"
st="$tmp/stomphacks"
echo "copying stomphacks -> $st"
mkdir -p "$st"
( cd "$src" && tar --exclude=.git --exclude=.venv --exclude=effects/duke --exclude=effects/probe --exclude='*/build' -cf - . ) | ( cd "$st" && tar -xf - )
mkdir -p "$st/.venv/Scripts" "$st/.venv/Lib"
cp "$src/.venv/Scripts/python.exe" "$st/.venv/Scripts/"
cp "$src/.venv/pyvenv.cfg" "$st/.venv/"
cp -r "$src/.venv/Lib/site-packages" "$st/.venv/Lib/"
py="$st/.venv/Scripts/python.exe"
# MS-60B+ category names for the container header (the upstream table is the MS-70CDR+ one; 9 = REVERB there,
# SFX on the MS-60B+, where LoopRoll and the BPM module live). Edits the temporary copy only.
"$py" - "$st/tools/zd2_from_scratch.py" <<'PY'
import re, sys
p = sys.argv[1]; s = open(p).read()
s2 = re.sub(r'GROUP_NAMES = \{[^}]*\}', 'GROUP_NAMES = {1: "DYNAMICS", 2: "FILTER", 3: "DRIVE", 4: "PREAMP", 5: "BASS AMP", 6: "MODULATION", 7: "PITCH SHIFT", 8: "SYNTH", 9: "SFX", 10: "DELAY", 11: "REVERB"}', s, count=1, flags=re.S)
assert s2 != s, "GROUP_NAMES table not found"
open(p, "w").write(s2)
PY
"$py" - "$here/ids/effect-authors.local.json" "$st/ids/effect-authors.json" <<'PY'
import json, sys
local, ledger_p = json.load(open(sys.argv[1])), sys.argv[2]
try: ledger = json.load(open(ledger_p))
except Exception: ledger = {"authors": []}
au = ledger.setdefault("authors", [])
idx = {a.get("nickname", "").lower(): i for i, a in enumerate(au)}
for a in local["authors"]:
    e = {k: a[k] for k in ("nickname", "name", "low16", "prefix", "status") if k in a}
    if a["nickname"].lower() in idx: au[idx[a["nickname"].lower()]].update(e)
    else: au.append(e)
json.dump(ledger, open(ledger_p, "w"), indent=1)
PY
python "$here/tools/bake_tables.py" "$here/effect/tables.bin"
python "$here/tools/make_manifests.py" >/dev/null
python "$here/tools/make_icons.py" >/dev/null
for n in 1 2 3; do
  d="$st/effects/cir$n"; mkdir -p "$d"
  cp "$here/effect/customir.c" "$here/effect/tables.bin" "$d/"
  cp "$here/effect/manifest_$n.json" "$d/manifest.json"
  ( cd "$st" && "$py" tools/zd2_make_effect.py "effects/cir$n/manifest.json" ) > "$here/build/build_$n.log" 2>&1 || { echo "build $n FAILED, see build/build_$n.log"; tail -30 "$here/build/build_$n.log"; exit 1; }
  mkdir -p "$here/build/cir$n"; cp -r "$d/build/." "$here/build/cir$n/"
  cp "$here/effect/icons/MBCSTIR$n.ZIC" "$here/build/cir$n/MBCSTIR$n.ZIC"   # our zic.py artwork replaces the generic icon
  mkdir -p "$here/out"; cp "$here/build/cir$n/MBCSTIR$n.ZD2" "$here/build/cir$n/MBCSTIR$n.ZIC" "$here/out/"
  echo "built CUSTOMIR$n -> build/cir$n"
done
echo "temp tree: $tmp"
