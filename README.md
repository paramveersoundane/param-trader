# param-trader

Dhan API based trading research setup. Step 1: connectivity.

## Setup
```
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # then edit .env
python scripts/test_connection.py
```
Get your client id and access token from the Dhan web portal (DhanHQ Trading APIs).
Access tokens expire; generate a new one when the test reports an auth error.
