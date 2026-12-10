#! /bin/bash

./reciever.py &

# Start the tunnel in the background, grab the URL, and trigger your script
ssh -R 80:localhost:5000 nokey@localhost.run 2>&1 | while read -r line; do
	PUBLIC_URL=$(echo "$line" | grep -oE 'https://[^ ]+\.lhr\.life')
	if [ -n "$PUBLIC_URL" ]; then
		echo "Tunnel created! URL is: $PUBLIC_URL"
	fi
done &

