#!/bin/bash
docker exec omnitrader-db pg_dump -U omnitrader omnitrader > backup_$(date +%Y%m%d_%H%M%S).sql
echo "Backup completed."