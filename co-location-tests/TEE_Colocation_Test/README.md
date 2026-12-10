# TEE_Colocation_Test

Quotes : contains all quotes collected

Create.sh : creates gcloud compute instances

Batch.sh : Create.sh generalized for all Regions

Script.sh : Script ran by all created instances

Reciever.py : recieves quotes and deletes instances

Setup.sh : runs reciever.py and sets up web-port tunnel


To Use:
    run setup.sh
    copy html
    run create.sh with html link (./create.sh -h for command line arguments)



# Data

All the interesting quotes are in quotes/us-central-1a.

The script in it will reorganize the raw data in to a readable form.
