# Android platform-tools (adb)

`adb.exe`, `AdbWinApi.dll` and `AdbWinUsbApi.dll` in this folder are Google's own
platform-tools for Windows, shipped with JARVIS so the phone tools work on a first
run with no internet, no Android Studio and nothing added to PATH. `NOTICE.txt` is
Google's licence notice for them and stays beside the binaries.

`jarvis.android.adb.find_adb` looks here first, then `JARVIS_ADB`, then PATH, then
the default SDK folder. A different adb on the laptop therefore cannot change what
JARVIS does.

`scripts/fetch-platform-tools.ps1` re-downloads the current release into this folder
when he wants a newer one; it is not needed for a fresh install.
