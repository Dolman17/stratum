# ADR-0009 Windows app
Status: accepted (Stage 5).

- **The app loads the same web build as the browser** from inside the installer, never from the server. A server fault or attack therefore cannot give a page access to the microphone commands.
- **`capture-core` holds all recording logic** apart from devices and windows, with time passed in. It is tested on Linux, and against the real API in `tests/e2e/desktop.spec.ts`, including a broken connection.
- **WAV at the device's own rate.** Part 0 is the header, written at the end, so parts can upload during the meeting and a crash can be repaired.
- **Silence is written while Windows sends no call audio.** Otherwise the two tracks would drift apart.
- **Each command is allowed per window.** The private panel can read the recording state but cannot start or stop a recording. There is no file, shell or general network permission.
- **Shortcuts cannot start a recording,** because starting needs a person to confirm that everyone was told.
- **The refresh token stays in Windows Credential Manager.** The screens receive only a 15-minute access token.
- **`@noble/hashes` computes checksums in the browser** for large recordings, because the built-in function needs the whole file in memory.
