import sys
import os
sys.path.append("/Users/milanbaros/Desktop/polfiBOT")
from ai_rewriter import _generate_ai_polish
from dotenv import load_dotenv

load_dotenv("api_key.env")

# Mock Event Data
event_data = {
    "type": "WHALE_ALERT",
    "category": "Politics",
    "market": "Donald Trump wins 2024 Election",
    "curr_price": 0.45,
    "whale_amount": 2500000,
    "whale_outcome": "Yes",
    "whale_side": "Buy",
    "total_volume": 45000000,
    "volume24h": 5000000,
    "surge_ratio": 3.2
}

draft = "Donald Trump at 45%. $2.5M 'Yes' position. $5M traded in 24h."

try:
    print("\n--- SAMPLE 1 ---")
    out = _generate_ai_polish(draft, event_data)
    print(out)
except Exception as e:
    print("Error:", e)
