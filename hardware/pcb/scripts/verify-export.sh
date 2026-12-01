#!/bin/sh
# Export only the current design. A failed design can generate explicitly review-only plots.
set -eu
case ${1:---manufacturing} in
    --check|--review|--manufacturing) mode=${1:---manufacturing} ;;
    *) echo 'Usage: verify-export.sh [--check|--review|--manufacturing]' >&2; exit 2 ;;
esac
[ "$#" -le 1 ] || exit 2
cd "$(dirname "$0")/.."
k=${KICAD_CLI:-kicad-cli}
py=${PYTHON:-python3}
sch=Pebble.kicad_sch
pcb=Pebble.kicad_pcb
project=Pebble.kicad_pro
out=${PEBBLE_EXPORT_DIR:-exports}

for input in "$sch" "$pcb" "$project"; do
    [ -s "$input" ] || { echo "Missing KiCad input: $input" >&2; exit 2; }
done
version=$("$k" version)
"$py" -c 'import sys; sys.path.insert(0, "scripts"); from verify_reports import supported_kicad; sys.exit(0 if supported_kicad(sys.argv[1]) else 2)' "$version" || {
    echo "KiCad 9.0.2 or a later 9.0 patch is required, found $version" >&2; exit 2;
}
mkdir -p "$out"
tmp=$(mktemp -d "$out/.pebble-export.XXXXXX")
trap 'rm -rf "$tmp"' EXIT HUP INT TERM

status() {
    rc=0
    printf '+ %s\n' "$*"
    "$@" || rc=$?
    printf 'exit=%s\n' "$rc"
    return "$rc"
}
run() {
    if status "$@" >"$tmp/last.log" 2>&1; then
        result=0
    else
        result=$?
    fi
    tee -a "$out/verification.txt" <"$tmp/last.log"
    return "$result"
}

printf 'KiCad %s; run mode: %s\n' "$version" "$mode" >"$out/verification.txt"
erc=0; drc=0; erc_report=0; drc_report=0; summary=0
run "$k" sch erc --severity-all --exit-code-violations --format json -o "$tmp/ERC.json" "$sch" || erc=$?
run "$k" pcb drc --all-track-errors --schematic-parity --severity-all --exit-code-violations --format json -o "$tmp/DRC.json" "$pcb" || drc=$?
run "$k" sch erc --severity-all --exit-code-violations -o "$tmp/ERC.rpt" "$sch" || erc_report=$?
run "$k" pcb drc --all-track-errors --schematic-parity --severity-all --exit-code-violations -o "$tmp/DRC.rpt" "$pcb" || drc_report=$?
run "$py" scripts/verify_reports.py "$tmp/ERC.json" "$tmp/DRC.json" "$project" --kicad-version "$version" || summary=$?
run "$k" sch export netlist --format kicadxml -o "$tmp/Pebble.xml" "$sch"
wiring=0
run "$py" scripts/verify_wiring.py "$tmp/Pebble.xml" || wiring=$?
design=0
run "$py" scripts/check_design.py --board "$pcb" --netlist "$tmp/Pebble.xml" --project "$project" --out "$tmp/design-review.json" || design=$?
case "$design" in 0|5) : ;; *) exit "$design" ;; esac
mv "$tmp/design-review.json" "$out/design-review.json"
for report in ERC.json DRC.json ERC.rpt DRC.rpt Pebble.xml; do
    [ -s "$tmp/$report" ] || { echo "Missing report: $report" >&2; exit 2; }
    mv "$tmp/$report" "$out/$report"
done
[ "$erc" = "$erc_report" ] && [ "$drc" = "$drc_report" ] || {
    echo 'Inconsistent KiCad JSON and text exit codes; not exporting.' >&2; exit 2;
}
for check in "$erc" "$drc" "$summary" "$wiring"; do
    case "$check" in 0|5) : ;; *) exit "$check" ;; esac
done
verdict=0
if [ "$erc" != 0 ] || [ "$drc" != 0 ] || [ "$summary" != 0 ] || [ "$wiring" != 0 ]; then verdict=5; fi
printf 'Native checks: ERC exit=%s; DRC exit=%s; wiring exit=%s; native gate exit=%s\n' "$erc" "$drc" "$wiring" "$verdict" | tee -a "$out/verification.txt"
printf 'Engineering/manufacturing contract exit=%s (5 means BLOCKED; see design-review.json)\n' "$design" | tee -a "$out/verification.txt"
if [ "$mode" = --check ]; then exit "$verdict"; fi
if [ "$mode" = --manufacturing ] && [ "$design" != 0 ]; then
    echo 'Engineering/manufacturing contract did not pass: no manufacturing outputs generated. See design-review.json; --review produces labeled review plots.' >&2
    exit "$design"
fi
if [ "$mode" = --manufacturing ] && [ "$verdict" != 0 ]; then
    echo 'CAD checks did not pass: no manufacturing outputs generated. Use --review to export labeled review data.' >&2
    exit "$verdict"
fi

if [ "$mode" = --manufacturing ]; then plot=gerbers; else plot=review-gerbers; fi
mkdir -p "$tmp/schematic-svg" "$tmp/$plot"
run "$k" sch export pdf -o "$tmp/Schematic.pdf" "$sch"
run "$k" sch export svg -o "$tmp/schematic-svg/" "$sch"
run "$k" pcb export svg --mode-single --page-size-mode 2 --exclude-drawing-sheet --layers F.Cu,F.Silkscreen,Edge.Cuts -o "$tmp/PCB-top.svg" "$pcb"
run "$k" pcb export svg --mode-single --page-size-mode 2 --exclude-drawing-sheet --mirror --layers B.Cu,B.Silkscreen,Edge.Cuts -o "$tmp/PCB-bottom.svg" "$pcb"
run "$k" pcb render --width 1400 --height 1000 --rotate 325,0,20 --zoom 0.96 --background opaque -o "$tmp/PCB-3D.png" "$pcb"
run "$k" pcb render --width 1400 --height 1000 --side bottom --rotate 20,0,0 --zoom 0.94 --background opaque -o "$tmp/PCB-bottom-3D.png" "$pcb"
run "$k" pcb export gerbers --layers F.Cu,In1.Cu,In2.Cu,B.Cu,F.Paste,B.Paste,F.Mask,B.Mask,F.Silkscreen,B.Silkscreen,Edge.Cuts --use-drill-file-origin -o "$tmp/$plot/" "$pcb"
run "$k" pcb export drill --drill-origin plot --excellon-separate-th --generate-map --map-format pdf -o "$tmp/$plot/" "$pcb"
run "$k" pcb export pos --exclude-dnp --smd-only --use-drill-file-origin --format csv --units mm --side both -o "$tmp/Placement.csv" "$pcb"
run "$py" scripts/placement.py "$tmp/Placement.csv" "$tmp/CPL.csv"
if [ "$mode" = --review ]; then
    printf '%s\n' 'Review plots only. Not a fabrication release.' >"$tmp/$plot/REVIEW-ONLY.txt"
else
    printf '%s\n' 'CAD gates passed. Verify stack-up, impedances, sourcing and assembly rotation before any order.' >"$tmp/$plot/READ-BEFORE-FAB.txt"
fi
for item in Schematic.pdf PCB-top.svg PCB-bottom.svg PCB-3D.png PCB-bottom-3D.png Placement.csv CPL.csv; do
    [ -s "$tmp/$item" ] || { echo "Missing export: $item" >&2; exit 2; }
    mv "$tmp/$item" "$out/$item"
done
mkdir -p "$out/schematic-svg" "$out/$plot"
cp "$tmp/schematic-svg/"*.svg "$out/schematic-svg/"
cp "$tmp/$plot/"* "$out/$plot/"
exit "$verdict"
