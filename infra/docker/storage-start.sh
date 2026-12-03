#!/bin/sh
# Starts SeaweedFS's S3 server inside the storage container, open only to the app's key pair.
set -eu
: "${AWS_ACCESS_KEY_ID:?set AWS_ACCESS_KEY_ID for the storage server}"
: "${AWS_SECRET_ACCESS_KEY:?set AWS_SECRET_ACCESS_KEY for the storage server}"
umask 077
cat > /tmp/s3.json <<EOF
{"identities": [{"name": "app",
  "credentials": [{"accessKey": "${AWS_ACCESS_KEY_ID}", "secretKey": "${AWS_SECRET_ACCESS_KEY}"}],
  "actions": ["Admin", "Read", "Write", "List", "Tagging"]}]}
EOF
exec weed mini -dir=/data -ip=127.0.0.1 -ip.bind=0.0.0.0 -admin.ui=false -s3.config=/tmp/s3.json
