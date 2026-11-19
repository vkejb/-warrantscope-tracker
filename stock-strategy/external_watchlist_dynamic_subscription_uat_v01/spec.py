from __future__ import annotations

SPEC_ID = "EXTERNAL_WATCHLIST_DYNAMIC_SUBSCRIPTION_UAT_V0_1"

FUNCTIONS = {
    "tick": {
        "function_id": "D20A280A",
        "subscribe_method": "SubscribeStockTick",
        "unsubscribe_method": "UnSubscribeStockTick",
        "callback_names": ["SubscribeStockTick", "SubscribeStocktick"],
        "archive_kind": "external_ticks",
    },
    "book": {
        "function_id": "D20A3C0A",
        "subscribe_method": "SubscribeFiveTickA",
        "unsubscribe_method": "UnSubscribeFiveTickA",
        "callback_names": ["SubscribeFiveTickA"],
        "archive_kind": "external_books",
    },
}

ACCOUNT_TOTAL_LIMIT = 3000
CONNECTION_CROSS_FUNCTION_LIMIT = 2000
SAME_FUNCTION_CALL_LIMIT = 200
SOURCE_DEADLINE = "08:55:00"
ACTIVATION_DEADLINE = "08:58:00"
ACK_TIMEOUT_SECONDS = 20
FIRST_QUOTE_TIMEOUT_SECONDS = 60
ARCHIVE_CONFIRM_TIMEOUT_SECONDS = 10
MAX_ARCHIVE_GAP_SECONDS = 120

SAFETY_CONTRACT = {
    "new_spark_login_allowed": False,
    "collector_restart_allowed": False,
    "formal_long_change_allowed": False,
    "order_api_allowed": False,
    "deployment_allowed": False,
}
