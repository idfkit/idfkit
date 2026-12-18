#!/usr/bin/env bash
# Install one EnergyPlus release for the integration tests, verified and trimmed.
#
#   install-energyplus.sh VERSION ASSET SHA256 DEST
#
# Downloads ASSET from the NREL/EnergyPlus GitHub release vVERSION, refuses it unless its SHA-256
# is SHA256, extracts it under DEST, and removes what no test reads: the documentation, the GUI
# tools and every example file not listed in
# .github/energyplus-example-files.txt. Prints the install directory (the one holding the
# `energyplus` executable) on stdout; 8.9.0 and 9.0.1 nest it one folder deeper than later
# releases. The workflow caches DEST, so this runs once per release and example-file list.
set -euo pipefail

version=$1 asset=$2 sha256=$3 dest=$4
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
keep_list="$here/../energyplus-example-files.txt"

archive=$(mktemp --suffix=.tar.gz)
trap 'rm -f "$archive"' EXIT

curl --fail --location --silent --show-error --retry 5 --retry-all-errors --retry-delay 5 \
  --output "$archive" "https://github.com/NREL/EnergyPlus/releases/download/v${version}/${asset}"
echo "${sha256}  ${archive}" | sha256sum --check --strict --quiet

mkdir -p "$dest"
tar --extract --gzip --file "$archive" --directory "$dest"

exe=$(find "$dest" -maxdepth 3 -name energyplus \( -type f -o -type l \) -print -quit)
if [[ -z "$exe" ]]; then
  echo "no energyplus executable in ${asset}" >&2
  exit 1
fi
root=$(dirname "$exe")

# The embedded Python stays, whatever its folder (python_standard_lib, later python_lib): releases
# 9.3 to 22.2 start it at launch and abort without it ("No module named 'encodings'").
rm -rf "$root"/Documentation "$root"/EPLaunch "$root"/VersionUpdater
find "$root/ExampleFiles" -mindepth 1 -maxdepth 1 -print0 | while IFS= read -r -d '' path; do
  if ! grep --quiet --fixed-strings --line-regexp "$(basename "$path")" "$keep_list"; then
    rm -rf "$path"
  fi
done

echo "$root"
