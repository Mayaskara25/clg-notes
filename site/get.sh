#!/bin/sh
# College notes reader for Linux: downloads the program and its fonts for this user only (no root), checks them, adds a menu entry.
# Run again to update or repair. Remove: rm -r ~/.local/share/college-notes-app ~/.local/share/college-notes ~/.local/bin/college-notes ~/.local/share/applications/notes-reader.desktop
set -eu
SITE=${NR_SITE:-@SITE@}
[ "$(uname -s) $(uname -m)" = "Linux x86_64" ] || { echo "This version is for Linux on a 64-bit Intel or AMD computer."; exit 1; }
for c in curl sha256sum tar; do command -v $c >/dev/null || { echo "Please install $c first."; exit 1; }; done
D=${XDG_DATA_HOME:-$HOME/.local/share}; A=$D/college-notes-app; T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
curl -fsSL "$SITE/reader/app.txt" -o "$T/list"
get() {   # get <kind> <file>: the address and the checksum come from the site's list
  row=$(awk -F'\t' -v k="$1" '$1==k' "$T/list" | tail -1); [ -n "$row" ] || { echo "There is no version for this computer yet."; exit 1; }
  url=$(printf '%s' "$row" | cut -f6); case $url in /*) url=$SITE$url;; esac
  curl -fL --progress-bar "$url" -o "$2"
  [ "$(sha256sum < "$2" | cut -d' ' -f1)" = "$(printf '%s' "$row" | cut -f4)" ] || { echo "The download was damaged. Nothing was installed."; exit 1; }
}
get linux-x86_64 "$T/nreader"; get fonts "$T/fonts.tar.gz"
chmod 755 "$T/nreader"
"$T/nreader" --version >/dev/null 2>"$T/why" || { cat "$T/why"; echo "It does not start here. It needs the libraries wayland, libxkbcommon and freetype, and a system from 2022 or later."; exit 1; }
mkdir -p "$A/fonts" "$D/applications" "$HOME/.local/bin"
tar xzf "$T/fonts.tar.gz" -C "$A/fonts"; mv "$T/nreader" "$A/nreader.new"; mv "$A/nreader.new" "$A/nreader"
ln -sf "$A/nreader" "$HOME/.local/bin/college-notes"
printf '[Desktop Entry]\nType=Application\nName=College notes\nExec="%s"\nIcon=%s\nCategories=Education;\nStartupWMClass=notes-reader\n' "$A/nreader" "$A/fonts/icon.png" > "$D/applications/notes-reader.desktop"
echo "Installed. Open \"College notes\" from your apps."
[ -n "${WAYLAND_DISPLAY:-}" ] || echo "Note: it needs a Wayland session (choose one on the login screen)."
