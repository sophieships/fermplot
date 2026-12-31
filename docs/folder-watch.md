# Send instrument files to fermPlot

1. Ask the administrator to enable Agent credentials (`FEATURE_AGENT_ACCESS_ENABLED=true`).
   Sign in as a scientist or admin in the receiving workspace. In **Settings → Agent
   credentials → New credential**, name the computer, select **Folder upload only**, choose
   an expiry and mint. Copy the one-time secret into a plain text file outside the export
   folder. Allow only the account running the watcher to read it.
2. Install Python 3.11 or later and unpack the fermPlot source on the computer. Open a
   terminal in `backend/app/portable`. Replace the quoted values below with the lab's
   fermPlot address and full paths. On Windows use `py -3` in place of `python3`.

   ```sh
   python3 -m fermplot.watch "https://lab.example.org" "EXPORT_FOLDER" --token-file "TOKEN_FILE"
   ```

   An existing portable installation also accepts `fp watch` with the same arguments.
3. Check **Upload → Inbox** within seven days. Follow any **already imported** link
   before creating a run. Identical copies link to the original run, even after a manual
   import. Choose **Review** for one export or select several and choose **Review selected**.
   Check the reader, timezone and run for each file, then **Confirm runs and import**.
   **Keep in inbox** leaves the staged copy for later. The watcher never assigns a run
   or edits an export.

## Private HTTPS

For a self-signed server, get its public PEM certificate over a trusted channel.
Compare its SHA-256 fingerprint with the administrator's copy through a second channel.
To display the fingerprint with Python, run this in the folder holding the certificate.

```sh
python3 -c "import ssl,hashlib; print(hashlib.sha256(ssl.PEM_cert_to_DER_cert(open('lab.pem').read())).hexdigest())"
```

Only if they match, add `--certificate "FULL_PATH_TO_LAB_PEM"` to the command and
its startup arguments on all three systems. Use the server name on the certificate.
This trusts the file only for this watcher. Repeat when it changes or is renewed
(the local certificate lasts 365 days).

## Start at sign-in

Use the same account, working folder and command each time. Keep the token out of the command.

- **Windows** — In Task Scheduler create a basic task triggered **When I log on**.
  Start `py.exe`, put everything after `py` in **Add arguments**, and set **Start in** to the
  portable directory. In the task settings clear the time limit.
- **macOS** — Save an executable `.command` file with `cd "PORTABLE_DIRECTORY" || exit 1`
  followed by the command on the next line. Add it under **Login Items → Open at Login**.
- **Linux** — In Startup Applications add `sh -c 'cd "PORTABLE_DIRECTORY" && exec python3 -m fermplot.watch "https://lab.example.org" "EXPORT_FOLDER" --token-file "TOKEN_FILE"'`.

Use a named folder inside the drive. Existing and new CSV, TSV, TXT and XLSX files up to 50 MiB in
that folder are sent after three quiet minutes. For a continuously growing export, add
`--interval 15` to save at most one snapshot every 15 minutes during a one-second pause.
Use this only when the controller closes or unlocks the file between complete records.
Otherwise write a temporary extension and rename when complete. Choose **View versions**
to compare arrivals from the same path before importing.
Links, subfolders and names starting with a dot or tilde are skipped.

Leave it running during outages. The private queue under the account's home directory
sends the backlog as soon as space and connectivity return. If the inbox is full,
review files in fermPlot. If an export is rejected, correct it and save the new bytes.
The watcher repeats the refusal at startup until a corrected copy is accepted.
Old data can remain in the queue file until overwritten.
Protect that account and its disk. To rotate a token,
replace the text file with a fresh token from the same user and workspace. Revoke old
tokens in Agent credentials. Ctrl+C stops the watcher.
