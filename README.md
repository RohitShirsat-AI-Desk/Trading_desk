# Trading_desk

## Run locally

The integrated Streamlit dashboard includes live market data, charts, a trade
log, a daily journal, and trading tools. It uses Yahoo Finance for market data
and SQLite for local storage by default.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
streamlit run dashboard.py
```

To start the simpler market-only view instead, run `streamlit run app.py`.

## Configure secrets

Create `.streamlit/secrets.toml` from `secrets.toml.example` and set a strong
`APP_PASSWORD` before exposing the app to other people. For example:

```bash
mkdir -p .streamlit
cp secrets.toml.example .streamlit/secrets.toml
```

Do not commit the secrets file. Without Supabase credentials, data is stored in
`trading.db` locally; this file is not persistent on Streamlit Community Cloud.

For persistent cloud storage:

1. Create a Supabase project and run [`supabase_setup.sql`](supabase_setup.sql)
   in its SQL Editor.
2. Set `SUPABASE_URL` and the project's **service role** key in the Streamlit
   app's Secrets settings. Never expose or commit the service role key.
3. Set `APP_PASSWORD` in Secrets. The app uses one shared journal identity, so
   keep access private.
4. Deploy this repository to Streamlit Community Cloud and set the app's main
   file to `dashboard.py`.

Optional Supabase credentials may also be provided as environment variables
for local development. Market feeds can be delayed or unavailable; confirm all
data independently. This application is not financial advice.