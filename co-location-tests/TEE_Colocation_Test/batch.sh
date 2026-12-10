#! /bin/bash

for zone in $(cat zones.txt); do
	./create.sh $1 $2 $3 $zone
done
