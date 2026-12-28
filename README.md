# HAS Masjid Salary Support Dashboard

## Update your Streamlit deployment

Upload gcc_web_app.py and requirements.txt to the root of your GitHub
repository. Set the Streamlit main file path to gcc_web_app.py. Commit to
the branch used by the deployment.

The app includes the published Google Sheets CSV URL. It refreshes every
60 seconds while the app is active. The dashboard is read-only.

## Features

- Malayalam interface with HAS Arabic-letter branding and geometric details
- Monthly contributors, paid and pending amounts, and upcoming turns
- Recipient ledger with amounts, contributing people, and reference numbers
  when a reference column exists in the sheet
- Monthly or all-month recipient view and search
- Committee reports and reminder message previews

Recipient totals include only records marked PAID with a recipient. Pending
or unassigned records are shown separately. The app does not infer missing
transaction references or send WhatsApp messages.

## Local run

    pip install -r requirements.txt
    streamlit run gcc_web_app.py
