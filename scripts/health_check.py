#!/usr/bin/env python3
"""Health check for the running API (no third-party deps)."""
import json
import sys
import urllib.request

URL = "http://localhost:8000/api/health"


def main() -> int:
    try:
        with urllib.request.urlopen(URL, timeout=5) as resp:
            data = json.loads(resp.read().decode())
        if data.get("status") == "ok":
            print("Health check passed:", data)
            return 0
        print("Health check failed:", data)
        return 1
    except Exception as exc:
        print(f"Health check error: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
