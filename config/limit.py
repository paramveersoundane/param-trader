"""
DhanHQ v2 API Rate Limits & Safety Guardrails Configuration.
Reference: https://dhanhq.co
Plan: Flat-rate Data API subscription (no per-request overage charges;
exceeding limits returns HTTP 429 / error codes 805, DH-904, or RL001).
"""

DHAN_RATE_LIMITS = {
    "data_api": {
        # Applies to Historical Daily, Intraday Minute, and Expired/Rolling Options
        "per_second": 5,
        "per_minute": None,
        "per_hour": None,
        "per_day": 100_000,
        "recommended_min_interval_sec": 0.25,  # ~4 req/sec safety buffer
        "max_days_per_rolling_option_call": 1,  # /v2/charts/rollingoption limit
    },
    "market_quote_api": {
        # Applies to Ticker, OHLC, and Full Quote snapshots
        "per_second": 1,
        "per_minute": None,
        "per_hour": None,
        "per_day": None,  # Unlimited
        "max_instruments_per_request": 1_000,
        "recommended_min_interval_sec": 1.05,
    },
    "option_chain_api": {
        "per_second": 1 / 3,  # 1 request every 3 seconds
        "max_unique_scrips_per_8_sec": 10,
        "per_day": None,  # Unlimited
        "recommended_min_interval_sec": 3.1,
    },
    "order_api": {
        "per_second": 10,
        "per_minute": 250,
        "per_hour": 1_000,
        "per_day": 7_000,
    },
    "non_trading_api": {
        # Portfolio, Holdings, Positions, Funds, Margin
        "per_second": 20,
        "per_day": None,  # Unlimited
    },
}

# Error classification rules for automated fetch loops
DHAN_RETRYABLE_ERROR_CODES = frozenset({
    "800",     # Internal Server Error
    "805",     # Too many requests / connections
    "DH-904",  # Rate Limit exceeded
    "DH-908",  # Transient Server Error
    "DH-909",  # Transient Network Error
    "RL001",   # Rate Limit (gateway)
})

DHAN_NON_RETRYABLE_ERROR_CODES = frozenset({
    "806",     # Data APIs not subscribed
    "807",     # Access token expired
    "808",     # Authentication failed
    "809",     # Access token invalid
    "810",     # Client ID invalid
    "811",     # Invalid expiry date
    "812",     # Invalid date format
    "813",     # Invalid security ID
    "814",     # Invalid request
    "DH-901",  # Invalid Authentication
    "DH-902",  # Invalid Access / Subscription
    "DH-905",  # Input Exception (bad fields/date range)
    "DH-906",  # Order Error
    "DH-911",  # Invalid Static IP
})

# Default pacing & backoff settings for local fetchers
DHAN_FETCH_DEFAULTS = {
    "min_delay_between_data_calls_sec": 0.25,
    "retry_backoff_sec": (1.0, 2.0, 4.0),
    "max_retries": 3,
    "local_cache_first": True,
}
