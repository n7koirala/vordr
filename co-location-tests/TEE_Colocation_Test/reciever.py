#! /bin/python3

from http.server import BaseHTTPRequestHandler, HTTPServer
import os

class FileReceiver(BaseHTTPRequestHandler):
    def do_POST(self):
        # 1. Extract the VM identity from the headers
        vm_id = self.headers.get('X-VM-Identifier', 'unknown_vm')
        
        zone = self.headers.get('ZONE', './')
        # 2. Read the binary payload size
        content_length = int(self.headers.get('Content-Length', 0))
        binary_data = self.rfile.read(content_length)
        
        directory = f"./quotes/{zone}"
        os.makedirs(directory, exist_ok=True)
        # 3. Save the 8000-byte file locally using the VM name
        filename = f"{directory}/{vm_id}.bin"
        with open(filename, "wb") as f:
            f.write(binary_data)
        
        print(f"[✓] Received and saved {len(binary_data)} bytes from {vm_id} -> {filename}")
        
        # 4. Respond to the VM confirming success
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"OK")
        os.system(f"gcloud compute instances delete {vm_id}-{zone} --zone={zone} -q &")

# Run the server locally on port 5000
print("Starting receiver on port 5000...")
HTTPServer(('127.0.0.1', 5000), FileReceiver).serve_forever()

