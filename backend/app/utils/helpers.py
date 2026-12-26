from datetime import datetime

def format_currency(amount: float) -> str:
    return f"${amount:,.2f}"

def calculate_cagr(start_value: float, end_value: float, years: float) -> float:
    if start_value <= 0 or years <= 0:
        return 0.0
    return (end_value / start_value) ** (1 / years) - 1