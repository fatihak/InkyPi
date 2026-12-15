import json
import requests

# Hardcoded expanded starter set of top 60 global assets
FULL_STATIC_LIBRARY = [
    # Indices
    {"s": "^GSPC", "n": "S&P 500 Index", "e": "INDEX"},
    {"s": "^NDX", "n": "Nasdaq 100 Index", "e": "INDEX"},
    {"s": "^FTSE", "n": "FTSE 100 Index", "e": "INDEX"},
    {"s": "^STOXX50E", "n": "Euro Stoxx 50 Index", "e": "INDEX"},
    {"s": "^GDAXI", "n": "DAX 40 Index", "e": "INDEX"},
    {"s": "GC=F", "n": "Gold Futures", "e": "COMMODITY"},
    {"s": "SI=F", "n": "Silver Futures", "e": "COMMODITY"},
    {"s": "CL=F", "n": "Crude Oil", "e": "COMMODITY"},
    
    # Popular UK LSE ETFs
    {"s": "VWRP.L", "n": "Vanguard FTSE All-World (Acc)", "e": "LSE ETF"},
    {"s": "VWRL.L", "n": "Vanguard FTSE All-World (Dist)", "e": "LSE ETF"},
    {"s": "VUAG.L", "n": "Vanguard S&P 500 (Acc)", "e": "LSE ETF"},
    {"s": "VUSA.L", "n": "Vanguard S&P 500 (Dist)", "e": "LSE ETF"},
    {"s": "VUKG.L", "n": "Vanguard FTSE 100 (Acc)", "e": "LSE ETF"},
    {"s": "VMID.L", "n": "Vanguard FTSE 250", "e": "LSE ETF"},
    {"s": "ISF.L", "n": "iShares Core FTSE 100", "e": "LSE ETF"},
    {"s": "EQQQ.L", "n": "Invesco EQQQ Nasdaq-100", "e": "LSE ETF"},
    
    # Top FTSE 100 Giants
    {"s": "DGE.L", "n": "Diageo plc", "e": "FTSE 100"},
    {"s": "RIO.L", "n": "Rio Tinto plc", "e": "FTSE 100"},
    {"s": "SHEL.L", "n": "Shell plc", "e": "FTSE 100"},
    {"s": "BP.L", "n": "BP plc", "e": "FTSE 100"},
    {"s": "AZN.L", "n": "AstraZeneca PLC", "e": "FTSE 100"},
    {"s": "GSK.L", "n": "GSK plc", "e": "FTSE 100"},
    {"s": "HSBA.L", "n": "HSBC Holdings plc", "e": "FTSE 100"},
    {"s": "BARC.L", "n": "Barclays PLC", "e": "FTSE 100"},
    {"s": "LLOY.L", "n": "Lloyds Banking Group", "e": "FTSE 100"},
    {"s": "ULVR.L", "n": "Unilever PLC", "e": "FTSE 100"},
    {"s": "RR.L", "n": "Rolls-Royce Holdings", "e": "FTSE 100"},
    {"s": "BATS.L", "n": "British American Tobacco", "e": "FTSE 100"},
    {"s": "REL.L", "n": "RELX PLC", "e": "FTSE 100"},

    # US Tech & Mega Caps
    {"s": "AAPL", "n": "Apple Inc.", "e": "NASDAQ"},
    {"s": "MSFT", "n": "Microsoft Corporation", "e": "NASDAQ"},
    {"s": "NVDA", "n": "NVIDIA Corporation", "e": "NASDAQ"},
    {"s": "AMZN", "n": "Amazon.com Inc.", "e": "NASDAQ"},
    {"s": "GOOGL", "n": "Alphabet Inc. (Google)", "e": "NASDAQ"},
    {"s": "META", "n": "Meta Platforms Inc.", "e": "NASDAQ"},
    {"s": "TSLA", "n": "Tesla Inc.", "e": "NASDAQ"},
    {"s": "AMD", "n": "Advanced Micro Devices", "e": "NASDAQ"}
]

with open("market_map.json", "w", encoding="utf-8") as f:
    json.dump(FULL_STATIC_LIBRARY, f, indent=2)

print("Saved market_map.json locally.")