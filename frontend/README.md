# Frontend

Streamlit dashboard for live token state, feed health, and milestone progress.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

The dashboard expects the backend API at `http://127.0.0.1:8000`. Override it with
`PUMPFUN_API_URL`.
