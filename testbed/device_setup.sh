#!/usr/bin/env bash
# Provision a new, isolated user directory with operator-supplied architecture-native binaries.
set -euo pipefail
[[ $# == 3 && "$1" == "dedicated-lab" ]] || { echo "usage: device_setup.sh dedicated-lab VERIFIED_BIN_DIR NEW_DIR"; exit 2; }
src="$(realpath "$2")"
target="$3"
mkdir -- "$target"
( cd "$src"; sha512sum -c SHA512SUMS )
for name in dtnd dtnsend dtnrecv; do
  grep -Eq "^[[:xdigit:]]{128} [ *]$name$" "$src/SHA512SUMS"
  install -m 0755 "$src/$name" "$target/$name"
done
"$target/dtnd" --version >"$target/daemon-version.txt"
uname -sm >"$target/platform.txt"
python3 --version >>"$target/platform.txt"
chronyc tracking >"$target/clock-before.txt"
