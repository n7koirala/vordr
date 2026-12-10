#!/bin/bash

# Path to gceprovenance binary relative to current directory
GCE_PROVENANCE="../../go-tdx-guest/tools/gceprovenance/gceprovenance"

if [[ ! -x "$GCE_PROVENANCE" ]]; then
    echo "Error: Executable not found at $GCE_PROVENANCE" >&2
    exit 1
fi

# Store results in a temporary location or process directly
results=$(
for quote in *.bin; do
        # Handle case where no matching files exist
        [[ -f "$quote" ]] || continue

        # Execute command and extract the PPID value
        ppid=$("$GCE_PROVENANCE" verify-host -quote "$quote" 2>/dev/null | awk '/^PPID:/ {print $2}')

        if [[ -n "$ppid" ]]; then
            printf "%s\t%s\n" "$ppid" "$quote"
        else
	    continue
            printf "%s\t%s\n" "UNKNOWN_PPID" "$quote"
        fi
    done
)

# Output sorted by PPID
echo "$results" | sort -k1,1 | column -t -s '\t'
