# Android email entry

Use Python 3.11+ on Linux or macOS with Android platform-tools on PATH.
Connect an authorized device over USB or wireless ADB. Run these commands
from this directory.

## Choose a device

```sh
adb devices -l
cp -n config.example.toml config.local.toml
chmod 600 config.local.toml
```

Edit the local copy to match the first column of the device list. An alias
can name a USB serial, a wireless endpoint or an mDNS service. Remove the
defaults section to require a choice when several transports are online.

Selection order is an explicit `-s SERIAL` or `-d ALIAS`, then
`ANDROID_SERIAL`, then the configured default, then the sole online device.
An unknown alias, missing selection target or ambiguous connection stops
the command. The selected transport ID pins all ADB commands to one connection.

## Enter an address

Put a single ASCII email address in a private file outside the checkout.
Focus an empty email field and verify the app and site on screen. Supply the
expected Android package. For example, to use Chrome on the tablet, run

```sh
./type-tablet-email -d tablet --package com.android.chrome "$HOME/.config/android-tools/email.txt"
```

The helper checks the foreground package, editor package, email input type
and cursor position. It cannot verify a browser origin or guarantee an empty
field. Keep focus unchanged until typing ends. Android versions and keyboards
vary, so review the result. The helper never taps Continue or enters passwords
or verification codes. Use the device password manager for credentials.

Only the listed project files are included by default. Keep personal data out
of example files, tests and commits. Git ignores local configuration, but
forced staging can include it and a cleanup can delete it. Keep a private backup.

Run `python3 -m unittest discover -s .` here for simulated ADB tests.
