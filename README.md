# GCC Malayalam Dashboard

## Deploy on Streamlit Community Cloud

1. Create a GitHub repository and upload these files to its root.
2. In Streamlit Community Cloud, choose Create app and select the repository and branch.
3. Set the main file path to gcc_web_app.py and deploy.

The supplied published Google Sheet URL is already included. The app reads it
on the Streamlit server and refreshes every 60 seconds while the app is active.
The Sheet must be published as CSV and accessible to the hosting server.

## Sheet columns

The first CSV row should contain headers. Preferred headers are:
Month, Contributor, Amount, PaidDate, Recipient

Use YYYY-MM for Month and YYYY-MM-DD for PaidDate. Leave PaidDate blank
until paid. Amount defaults to 2500. In the dashboard, open the sheet
information page to map other header names to these fields.

If the sheet cannot be read, the dashboard labels the displayed data as sample
or previously loaded data. This deployment has read-only sheet access.
Reminder previews do not send WhatsApp messages.

## Run locally

    pip install -r requirements.txt
    streamlit run gcc_web_app.py

To use a different published CSV, set the GCC_SHEET_URL environment variable
on the host before starting the app.
