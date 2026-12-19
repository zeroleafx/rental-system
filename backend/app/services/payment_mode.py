import os

PAYMENT_MODES = ("mock", "ecpay")


def payment_mode() -> str:
    """mock: simulated gateway; ecpay: 綠界; anything else: payments disabled."""
    value = os.getenv("RENTAL_PAYMENT_MODE", "")
    return value if value in PAYMENT_MODES else "disabled"
