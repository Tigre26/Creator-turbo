#!/bin/sh
# Avvio della pagina "Abbina colori" (voce startup del plugin): lo stesso
# Python che usa oc-plugin.
QUI=$(cd "$(dirname "$0")" && pwd)
for py in /usr/data/python-hf/bin/python3 /usr/data/opencreator/klipper/klippy-env/bin/python python3; do
    if command -v "$py" >/dev/null 2>&1; then
        exec "$py" "$QUI/server.py"
    fi
done
echo "Python non trovato" >&2
exit 1
