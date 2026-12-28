# GCC Malayalam Dashboard

## Deploy or update

Upload gcc_web_app.py and requirements.txt to the root of your GitHub
repository. In Streamlit Community Cloud set the main file path to
gcc_web_app.py. If already deployed, commit the updated file to the branch
used by Streamlit and reboot the app if needed.

The provided published Google Sheets CSV URL is included in the Python file.
The server fetches it on startup and every 60 seconds while the app is active.
Use the sheet refresh button to fetch it immediately.

## Live sheet format

The app detects the header row within the first 50 rows. It supports the
provided Month-Year, Name (Malayalam), Status, Recipient, Payment Date and
Amount columns. Blank month cells inherit the preceding month for paired
contributors. Month labels such as Dec-26 are supported. Amounts come from
the sheet. PAID and PENDING determine payment status, including when a
payment date has not been entered.

Only normalized contribution records are sent to the dashboard. The app
shows a connection or format error if the sheet cannot be read. It does not
substitute sample records.

The dashboard is read-only. Reminder previews do not send WhatsApp messages.

## Run locally

    pip install -r requirements.txt
    streamlit run gcc_web_app.py
