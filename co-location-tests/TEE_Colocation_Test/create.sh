#! /bin/bash

if [ "$1" == "-h" ]; then
        echo "Usage: PROJECT=<GCP_PROJECT> SERVICE_ACCOUNT=<SA_EMAIL> ./create.sh link name num zone"
        exit 1
fi

LINK=$1
NAME=$2
NUM=$3
ZONE=$4

for num in $(seq 1 "$NUM"); do
        # Define the startup script cleanly per iteration
        STARTUP_SCRIPT=$(cat <<EOF
#! /bin/bash

head -c 64 /dev/urandom > /tmp/challenge.bin
mkdir -p /sys/kernel/config/tsm/report/report0
cat /tmp/challenge.bin > /sys/kernel/config/tsm/report/report0/inblob
cat /sys/kernel/config/tsm/report/report0/outblob > /tmp/quote.bin
curl -s -X POST -H "X-VM-Identifier: ${NAME}${num}" -H "Zone: ${ZONE}" -H "Content-Type: application/octet-stream" --data-binary "@/tmp/quote.bin" "$LINK"
EOF
)

        gcloud beta compute instances create "${NAME}${num}-${ZONE}" \
                --project="${PROJECT:?set PROJECT to your GCP project}" \
                --zone="$ZONE" \
                --machine-type=c3-standard-4 \
                --network-interface=network-tier=PREMIUM,nic-type=GVNIC,stack-type=IPV4_ONLY,subnet=default \
                --metadata=startup-script="$STARTUP_SCRIPT" \
                --no-restart-on-failure \
                --maintenance-policy=TERMINATE \
                --provisioning-model=SPOT \
                --preemption-notice-duration=0s \
                --instance-termination-action=STOP \
                --service-account="${SERVICE_ACCOUNT:?set SERVICE_ACCOUNT to the project compute service account}" \
                --scopes=https://www.googleapis.com/auth/devstorage.read_only,https://www.googleapis.com/auth/logging.write,https://www.googleapis.com/auth/monitoring.write,https://www.googleapis.com/auth/service.management.readonly,https://www.googleapis.com/auth/servicecontrol,https://www.googleapis.com/auth/trace.append \
                --create-disk=auto-delete=yes,boot=yes,device-name=instance-template-20260922-20261006-233224,image=projects/ubuntu-os-accelerator-images/global/images/ubuntu-accelerator-2604-amd64-with-nvidia-595-v20261027,mode=rw,size=10,type=pd-balanced \
                --no-shielded-secure-boot \
                --shielded-vtpm \
                --shielded-integrity-monitoring \
                --labels=goog-ec-src=vm_add-gcloud \
                --reservation-affinity=none \
                --confidential-compute-type=TDX
done
