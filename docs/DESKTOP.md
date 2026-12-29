# The Windows app
It shows the same screens as the browser, and adds recording of both sides of a call, shortcuts that work in any program, a private panel, and a daily reminder that saves an encrypted backup on this computer. Windows 10 or 11, 64-bit.

## Install
1. In GitHub, open Actions, **Windows app**, and run it, or open the run that the label `installer` started on a pull request. Download `stratum-windows`. Before merging a change to the app or its screens, add that label and wait for the build to pass.
2. Run `Stratum_1.2.0_x64-setup.exe`. It installs for your user only and adds Microsoft WebView2 if Windows lacks it. The MSI is for managed computers.
3. **Without a signing certificate, Windows SmartScreen warns you** and the app says that it is an unsigned development build. To sign, add the repository secrets `WINDOWS_CERTIFICATE_BASE64` and `WINDOWS_CERTIFICATE_PASSWORD`.
4. Enter your server's `https://….ts.net` address, choose **Get a code**, and approve the code in your signed-in browser.

To update, quit Stratum from its icon near the clock and install the newer version over the old one. Recordings that wait to upload, backups and backup settings are kept.

**Update the server first.** Backups to this computer need the server version that came with them. See Upgrade in [OPERATIONS.md](OPERATIONS.md).

## Record a meeting
Choose a capture mode and record permission under Prepare. In the meeting, choose the microphone and the call audio, test the sound, tell everyone, tick the confirmation, and start. The window title and the icon near the clock say that Stratum is recording. Closing the window during a recording only minimises it.

A shortcut can stop, pause or bookmark. It cannot start a recording, because you must confirm that people were told.

## How recordings are protected
- The microphone and the call audio are separate files at the device's own sample rate.
- Each five seconds is encrypted and written to disk. After a crash, at most the last five seconds are lost, and the recording appears under Settings, Windows app, ready to upload.
- Parts upload during the meeting. If the connection drops, recording continues and the upload resumes later.
- The local copy is deleted only after the server confirms the checksum of the whole file.
- Recording does not start with less than 2 GB free, and it stops safely at 512 MB. One file holds about 5 hours of 48 kHz stereo.
- The encryption key and the sign-in token are in Windows Credential Manager. The app accepts only an HTTPS `.ts.net` address with a certificate that Windows trusts.

The private panel asks Windows to leave it out of screen sharing. Microsoft does not guarantee that, so check with a test share first.

## Back up to this computer
Every day at 09:00 London time, summer or winter, Windows asks: **Would you like to back up Stratum to this computer?**

| Button | What happens |
|---|---|
| Yes, back up now | Stratum opens its Backups page and shows progress. The server makes a fresh backup, and the app downloads it and compares the whole file with the server's hash |
| Later, Escape or the close button | Asks again in 60 minutes, as often as you like, until midnight |
| No, skip today | Asks again tomorrow at 09:00 |

### Set it up
1. Sign in to the app as the owner. Nobody else can make or download backups.
2. Open **Settings, Backups**. Tick **Start Stratum with Windows**. It is off until you do, and without it reminders appear only after you open Stratum.
3. Change the folder if you want, for example to another drive. The first folder is `Documents\Stratum\Backups`. If OneDrive or another service copies your Documents, it copies these large encrypted files too.
4. Choose **Test reminder** to see the reminder, then **Back up now** once.
5. Keep the master key in a safe place that is not this computer. **The backup cannot be opened without it.** It is never in the backup and never sent to this computer.

### Good to know
- With reminders on, closing the window leaves Stratum running near the clock. To stop it, right-click the icon and choose Quit.
- If the computer was off or asleep at the reminder time, the reminder appears within about 15 seconds of signing in or waking, once for that day.
- A reminder waits while a meeting is being recorded.
- Only one backup runs at a time. If the server is already making one, the app uses that one.
- A download is a `.part` file until it has been checked. If it is interrupted, **Retry** continues it for up to two hours. After that a fresh backup is made.
- Existing files are never replaced. Nothing is deleted unless you turn on **Remove old backups automatically**. Then Stratum removes only its own oldest downloads in the current folder, after a new backup has been checked, and lists each removal.
- **Check** in the history reads a saved file again and finds later damage. "Last verified" is the latest such check or download.
- If a backup fails, the message says whether Tailscale or the server is the likely cause, and offers Retry and Later.
- The server records each request, download, checked copy and failure in the audit log. If the server cannot be reached, the app reports the outcome later.

To get your data back from one of these files, follow **Restore from a backup on a Windows computer** in [OPERATIONS.md](OPERATIONS.md).

## Uninstall, and remove leftovers
Use Windows Settings, Apps. If recordings are waiting, the uninstaller tells you and keeps them in `%LOCALAPPDATA%\uk.stratum.desktop\spool`. To remove everything, first upload or delete them in Settings, Windows app. After uninstalling, delete `%LOCALAPPDATA%\uk.stratum.desktop` and `%APPDATA%\uk.stratum.desktop`, and the two `Stratum` entries in Credential Manager. Then end the session in Settings, Your account.

## Test on a real Windows computer
This has **not** been done. The recording core is tested against the real server, and the app compiles and packages, but no build machine has a sound device or Teams. Recording is not certified until a person completes this list.

- [ ] Installs, starts, connects to the real server, and refuses an address with an untrusted certificate
- [ ] Lists the right microphones and speakers; the three-second test moves both meters
- [ ] A 10-minute Teams call: both files are clear, the same length, and in step at the end
- [ ] The same with a USB headset, a Bluetooth headset, and speakers at 44.1 kHz
- [ ] A headset unplugged and plugged in again: the message appears, silence fills the gap, recording continues
- [ ] Pause and resume; nothing said during the pause is in either file
- [ ] Tailscale turned off for five minutes: recording continues, then the upload finishes with a matching checksum
- [ ] The app ended in Task Manager: the recording can be uploaded after a restart
- [ ] Each shortcut works while Teams has the focus; one already used by another program is refused
- [ ] The private panel during a Teams window share, a screen share and a Teams recording: write down what others saw
- [ ] Two hours without a break: memory use stays level
- [ ] Update over an existing installation, then uninstall with a recording waiting

**Connections**
- [ ] Settings, Connections, Connect: your normal browser opens the provider's page, and after approval the app shows the account within a few seconds

**Backups**
- [ ] Test reminder: the dialog has three buttons and appears above a full-size window, and above Teams
- [ ] At 09:00 with the window closed: the reminder appears, and Yes shows progress and then a Windows notification
- [ ] Later: it returns after 60 minutes. No: it does not return until 09:00 the next day
- [ ] Asleep at 09:00, then woken: one reminder. Shut down at 09:00, then signed in with Start with Windows on: one reminder
- [ ] Start with Windows appears in Windows Settings, Apps, Startup, starts without a window, and is gone after it is turned off and after uninstalling
- [ ] Tailscale disconnected: the message says so, and Retry works after it is connected again
- [ ] The computer put to sleep during a real download, then woken: it continues or offers Retry
- [ ] A USB drive as the folder, then unplugged: a clear message, and nothing is lost
- [ ] A full-size backup from your real server: time, and memory use
- [ ] A backup from this computer restored on a test server

## Build it yourself
On Windows, with Node 22, Rust and the Visual Studio C++ build tools:
```bash
npm ci
```
```bash
cd apps/desktop && npx tauri build
```
On Linux, `npx tauri build --target x86_64-pc-windows-gnu --bundles nsis` makes a test installer (needs `gcc-mingw-w64-x86-64`, `nsis` and `libayatana-appindicator3-dev`).
