# The Windows app
It shows the same screens as the browser, and adds recording of both sides of a call, shortcuts that work in any program, and a private panel. Windows 10 or 11, 64-bit.

## Install
1. In GitHub, open Actions, **Windows app**, and run it. Download `stratum-windows`.
2. Run `Stratum_1.0.0_x64-setup.exe`. It installs for your user only and adds Microsoft WebView2 if Windows lacks it. The MSI is for managed computers.
3. **Without a signing certificate, Windows SmartScreen warns you** and the app says that it is an unsigned development build. To sign, add the repository secrets `WINDOWS_CERTIFICATE_BASE64` and `WINDOWS_CERTIFICATE_PASSWORD`.
4. Enter your server's `https://….ts.net` address, choose **Get a code**, and approve the code in your signed-in browser.

To update, install the newer version over the old one. Recordings that wait to upload are kept.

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

## Build it yourself
On Windows, with Node 22, Rust and the Visual Studio C++ build tools:
```bash
npm ci
```
```bash
cd apps/desktop && npx tauri build
```
On Linux, `npx tauri build --target x86_64-pc-windows-gnu --bundles nsis` makes a test installer (needs `gcc-mingw-w64-x86-64`, `nsis` and `libayatana-appindicator3-dev`).
