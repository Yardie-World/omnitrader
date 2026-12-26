#!/bin/bash
mkdir -p infra/nginx/ssl
openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
    -keyout infra/nginx/ssl/key.pem \
    -out infra/nginx/ssl/cert.pem \
    -subj "/CN=localhost"
echo "SSL certificates generated."