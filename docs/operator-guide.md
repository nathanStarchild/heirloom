# Heirloom operator guide

This guide is for anyone in the household who photographs and catalogues
documents. You do not need technical knowledge. If a step does not work, see
[Troubleshooting](#troubleshooting).

## 1. One-time setup

Someone comfortable with computers does this once.

1. Set up the laptop and the Google account by following the
   [README](../README.md): "Development setup" and "Google setup (once)".
2. Add the settings (secret key, allowed addresses, Google details) to the end
   of the file `.venv/bin/activate`, as shown in the README under "Starting the
   app from a script". Keep a private copy of those lines somewhere safe.
3. On the phone, turn on the Chrome setting that lets the camera work on the
   home network. Follow "Phone setup (Chrome flag)" in the README.

## 2. Starting the app

1. Make sure the laptop is on the home Wi-Fi.
2. Open a terminal and run `scripts/heirloom-start.sh` (from the Heirloom
   folder).
3. The script prints one or more addresses like `http://192.168.1.20:8000`.
   Open one of them in the laptop's browser. If a line says `WARNING`, ask the
   person who did the setup to add that address to the allowed addresses.
4. Leave the terminal window open while you work.

## 3. Adding an item and its people

1. Click **New item**.
2. Type a title, then choose the main person. Type a name to search; if the
   person is new, choose the option to add them.
3. Add other people who appear in the document under **Associated people**.
   An item needs at least one person.
4. Fill in whatever else you know, such as the date, type, language and notes.
   Partial dates are fine, for example only a year. If you are unsure of the
   date, click **Add end date for a range** and enter, for example, 1900 to
   1908, or 1923 month 1 to 1923 month 6.
5. Click **Save**.

## 4. Connecting the phone and photographing pages

1. Open the item and find the camera panel. Click **Connect phone**. A QR code
   appears.
2. On the phone (same Wi-Fi), scan the QR code and open the link.
3. On the laptop, click **Allow** when the phone asks to join. Click **Deny** if
   you do not recognise it.
4. Optional, but recommended: on the **Connect phone** page (in the navbar), put
   a typical page under the camera and click **Lock brightness and colour**.
   This stops the phone re-adjusting so photos come out lighter or darker.
   Click **Lock again** if the lighting changes, or **Unlock** to go back to
   automatic. Some phones cannot lock colour; the page says so. Click **Take
   test photo** to check focus and detail; test photos are never uploaded.
5. Lay the first page flat and click **Take photo**. The photo appears on the
   laptop. Click it to zoom in to full size on that spot, and click again to
   fit it back on screen.
6. Check the photo. If it is sideways or upside down, use the rotate buttons
   beside the photo details; rotating does not reduce quality. The next photo
   is turned the same way automatically. Then choose:
   - **Upload** to keep it;
   - **Retake** to take it again;
   - **Discard** to throw it away.
7. Photograph the pages in order, first page first. Photos are numbered in the
   order you upload them.
8. Keep the phone screen on and awake while you work.
9. If you upload a photo by mistake, click **Delete** beside it in the photo
   list and confirm. An uploaded photo goes to Google Drive's trash, where it
   can be restored for 30 days. A photo that has not uploaded yet is gone for
   good. You cannot delete a photo while it is uploading; wait a moment.

## 5. Checking that everything uploaded

1. Each photo on the item page has a coloured label: **Uploaded** (green) is
   safe in Google Drive; **Pending** or **Uploading** is on its way; **Failed**
   (red) needs a retry.
2. On the item list, a yellow warning triangle means that item has a photo that
   is not uploaded yet or a phone photo you have not reviewed.
3. Click **Needs attention** in the top bar. A red number there counts the
   problems. The page lists them by item. Click **Retry all uploads** to try
   them again, or **Retry** beside one photo.
4. When the page says "Everything is uploaded and reviewed", you are done.

## 6. Stopping the app

1. Click into the terminal window and press **Ctrl+C**.
2. Wait. The app uploads any waiting photos and then backs up the database to
   Google Drive.
3. Check that it prints **Photo upload: OK** and **Database backup: OK**. If it
   says **FAILED**, start the app again later and stop it again, or ask for help.
4. Close the terminal only after those lines appear.

## 7. At a new location

The laptop gets a new address on every network.

1. Connect the laptop and phone to the same Wi-Fi.
2. Start the app. Note the new address it prints.
3. If the script prints a `WARNING` about the address, add the address to
   `DJANGO_ALLOWED_HOSTS` in `.venv/bin/activate`, separated by commas, and
   start again. Update `HEIRLOOM_PHONE_BASE_URL` too if you use it.
4. The phone setting from step 1 may need the new address added; see the README.

## 8. Who can see what

- Anyone on the same Wi-Fi network can open the app. There is no password.
- Never run the app on public, café, hotel or guest Wi-Fi.
- Who can see the photos in Google Drive is controlled in Google Drive's own
  sharing settings, not in this app.

## 9. Restoring from a backup

Use this only if the database is lost or damaged.

1. Stop the app (section 6).
2. In Google Drive, open the Heirloom archive folder, then the **Backups**
   folder. Download the newest file (the name ends in the latest date and time).
3. Find the current database file: `db.sqlite3` in the Heirloom folder, or the
   file named in `HEIRLOOM_DATABASE_PATH`. Rename it (for example
   `db.sqlite3.old`) so you keep it.
4. Copy the downloaded file into its place with the original name.
5. In a terminal in the Heirloom folder, run `source .venv/bin/activate`, then
   `python manage.py migrate`.
6. Start the app (section 2) and check your items are there.

## Troubleshooting

| What you see | What to do |
|---|---|
| The phone can't open the page | Check the phone and laptop are on the same Wi-Fi (not a guest network). Check the address matches the one the script printed; it changes on new networks, so scan a new QR code. If the page is refused, add the address to `DJANGO_ALLOWED_HOSTS`. If the laptop's firewall is on, allow port 8000 (see the README). |
| The phone says it cannot "treat as secure" or the camera will not start | The Chrome setting is missing or has the wrong address. Redo "Phone setup (Chrome flag)" in the README, then restart Chrome. |
| The camera is blocked | In Chrome on the phone, tap the lock or settings icon beside the address, open Site settings, and allow the camera. Reload the page. |
| The phone shows "disconnected" | Click **End session**, then **Connect phone** on the laptop and scan the new QR code. Keep the phone screen on and unlocked. |
| An upload failed | Click **Retry** on the photo, or use **Needs attention** and **Retry all uploads**. If it keeps failing, stop the app and start it again, or run `python manage.py upload_pending`. The error under the photo says why. |
| A Google sign-in error | The Google token has expired or been revoked. The owner of the Drive account runs `python manage.py drive_authorize --folder-id <existing id>` and updates `GOOGLE_DRIVE_REFRESH_TOKEN` in `.venv/bin/activate`. |
| The page looks plain or unstyled | Start the app with `scripts/heirloom-start.sh`, which serves the page styling. Starting it any other way can leave it out. |
| "database is locked" | Wait a few seconds and try again. If it keeps happening, make sure only one copy of the app is running. |
