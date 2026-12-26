#!/bin/bash
if [ -z "$1" ]; then
  echo "Usage: $0 <backup_file.sql>"
  exit 1
fi
docker exec -i omnitrader-db psql -U omnitrader omnitrader < "$1"
echo "Restore completed."