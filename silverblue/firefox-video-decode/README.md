# Firefox Flatpak video decoding on Silverblue

On December 9, 2026, a freshly launched Firefox 162.0 Flatpak on the desktop played local H.264, VP9 and AV1 clips after an update, during the same boot. Two existing Firefox instances were still running the previous app commit. The test confirmed playback. Hardware decoding remained unconfirmed.

## Reproduce the playback test

From this directory, run the following in a graphical desktop session with the Firefox Flatpak installed. The host FFmpeg needs the `libopenh264`, `libvpx-vp9` and `libaom-av1` encoders to generate the samples.

```sh
./test-playback
```

The script generates three two-second, 640×360, 30 fps clips and launches Firefox with a temporary profile. Each clip must reach its end and present at least one frame. The script prints the decoder selection and frame counts, exits nonzero for a failed or incomplete run, and closes the test instance. The directory printed at startup retains the clips, profile, `playback.log` and any `va.trace.*` files for inspection.

The original traced run produced these decoder log excerpts and browser playback counters:

| Clip | Firefox decoder log excerpt | Total frames | Dropped |
| --- | --- | ---: | ---: |
| H.264 | `description: ffmpeg video decoder (RDD remote), process: rdd, codec: h264` | 60 | 1 |
| VP9 | `description: ffvpx video decoder (RDD remote), process: rdd, codec: vp9` | 60 | 0 |
| AV1 | `description: ffvpx video decoder (RDD remote), process: rdd, codec: av1` | 60 | 0 |

Firefox registered both `FFmpeg(OS library)` and its bundled `FFmpeg(FFVPX)`. Its VA-API trace showed the Radeon driver opening successfully and reporting codec profiles. The trace contained no frame submissions via `vaBeginPicture`. To sample GPU engine activity during a longer playback session, identify the relevant Firefox decoder PID with `pgrep -a -x 'RDD Process'` and run `python3 gpu-counters.py PID --seconds 10`. A growing video-decode engine counter provides evidence for that process. Missing counters or activity only on other engines leave hardware decoding unresolved.

## Identify the FFmpeg library

The Firefox package selects a Freedesktop runtime. That runtime declares the optional codec extension and the branch Flatpak mounts when present. On the tested build these were `org.freedesktop.Platform//25.08` and `org.freedesktop.Platform.codecs-extra//25.08-extra`. Flatpak normally installs the extension automatically. Firefox loads a compatible FFmpeg library by its shared-library name, such as `libavcodec.so.61`. [Flatpak extension documentation](https://docs.flatpak.org/en/latest/extension.html) · [Mozilla FFmpeg runtime linker](https://github.com/mozilla-firefox/firefox/blob/main/dom/media/platforms/ffmpeg/FFmpegRuntimeLinker.cpp)

```sh
flatpak info --show-runtime org.mozilla.firefox
flatpak info --show-metadata org.freedesktop.Platform//25.08 |
    grep -A4 '^\[Extension org.freedesktop.Platform.codecs-extra\]$'
flatpak info org.freedesktop.Platform.codecs-extra//25.08-extra
```

The base runtime and the extension both shipped a library named `libavcodec.so.61.19.101`. In a separate check, two running Firefox decoder processes mapped `/usr/lib/x86_64-linux-gnu/codecs-extra/lib/libavcodec.so.61.19.101`. The mapped inode matched the extension file. These commands show the mapped device (hex major:minor), inode and path alongside the installed file's device and inode. GNU stat's `-L` follows the shared-library symlink. Run them as the desktop user while a decoder process exists.

```sh
for pid in $(pgrep -x 'RDD Process'); do
    awk '/\/libavcodec\.so/ {print $4, $5, $6; exit}' "/proc/$pid/maps"
done
ext=$(flatpak info --show-location org.freedesktop.Platform.codecs-extra//25.08-extra)
stat -Lc '%Hd:%Ld (decimal device) %i %n' "$ext/files/lib/libavcodec.so.61"
```

## Why a reboot appeared to help

Flatpak history recorded removal of the 25.08 codec extension on November 14 and reinstallation on November 15. That gap could explain H.264 failures during that window. On November 19 the extension, runtime and Firefox all updated. A Firefox instance started on November 22 still logged `NS_ERROR_DOM_MEDIA_FATAL_ERR` on November 23–24. The errors did not identify the codec or cause.

On November 25 the desktop rebooted into a newer kernel, then received another Firefox update. There was no recorded successful playback test between those events to isolate the fix. On December 9 the new Firefox instance passed the playback test without rebooting. To diagnose a recurrence, compare the running and installed app commits, then fully quit and relaunch Firefox and repeat the test during the same boot.

```sh
flatpak ps --columns=application,commit,runtime-commit
flatpak info --show-commit org.mozilla.firefox
flatpak history --columns=time,change,application,branch,commit
journalctl --list-boots
```
