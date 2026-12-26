import re
from datetime import datetime

def validate_symbol(symbol: str) -> bool:
    """Ensure symbol contains only valid characters."""
    return bool(re.match(r'^[A-Z0-9.\-]+$', symbol))

def validate_date_range(start: str, end: str) -> bool:
    try:
        start_dt = datetime.strptime(start, "%Y-%m-%d")
        end_dt = datetime.strptime(end, "%Y-%m-%d")
        return start_dt < end_dt
    except ValueError:
        return False