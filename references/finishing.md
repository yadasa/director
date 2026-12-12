# Rendering and checks

Choose the renderer to suit the shot. Keep a requested or working pipeline. FFrames can handle a repeatable timeline, typography and camera. A compositor can hold the masks, backgrounds and film finish. For new painted poses, specify the fixed landmarks, actor, contact and one change from the adjacent drawing. Inspect the actual result against both neighbors. The helper below assembles finished frames and audits films. Create the art, animation and mix in the project's tools.

## Encode a new MP4

Use [finish.py](../scripts/finish.py) with Python 3.9+ and modern FFmpeg and ffprobe on PATH. In PowerShell set `$finish` to the absolute path of that script in this skill. Run in the film's workspace. Keep the frames in a dedicated folder, starting with `000000.png`, then `000001.png`. Use one flattened SDR RGB image for every **delivery frame**, all the same even size. Repeat only the layers being held. The helper expects an unbroken sequence, refuses to overwrite a film and checks the encoded result before moving it into place.

```powershell
# Six seconds of kinetic type with a finished mix
python $finish render work/wide outputs/wide-v1.mp4 --fps 60 --frames 360 --size 1920x1080 --mix work/mix.wav

# A picture-only reframe, keeping the previous timing and audio
python $finish render work/portrait outputs/portrait-v1.mp4 --fps 60 --frames 360 --size 1080x1920 --lock outputs/wide-v1.mp4

# Eight seconds of silent painted animation
python $finish render work/paint outputs/paint-v1.mp4 --fps 30 --frames 240 --size 1080x1440 --silent
```

Supply a complete, synchronized, full-length mix starting at zero. Include intentional silence in the mix. `--mix` encodes AAC. `--lock` copies the approved audio stream if present and compares timestamps, duration and a hash of decoded PCM. Use an MP4-compatible master with a zero start for this render path. For other codecs, variable frame rates, multiple tracks, HDR or alpha delivery, use the appropriate native export pipeline.

## Audit an existing single-video, single-audio or silent export

```powershell
python $finish check outputs/film.mp4 --fps 30000/1001 --frames 300 --size 1080x1920 --sound
python $finish check outputs/repair.mp4 --lock work/approved.mp4
```

Use the exact frame rate, including a fraction where applicable. The checker decodes the whole file and compares only the expectations supplied. Omit `--fps` to inspect a variable-rate cut. Review any audio start or end offsets and the sample peak. A matching audio hash confirms content, while a timestamp comparison confirms placement. Neither proves the original sync was right. Check the visible frame where each cue belongs.

For an exact hold or contact, extract the affected interval with both neighbors. Use a fresh folder. This example writes frames 735 through 740 inclusive with their original zero-based frame numbers.

```powershell
New-Item -ItemType Directory -Path work/hold-v2
ffmpeg -v error -n -i outputs/repair.mp4 -vf "select=between(n\,735\,740)" -fps_mode passthrough -start_number 735 "work/hold-v2/%06d.png"
```

For a protected ending, compare the same decoded frames with the approved cut alongside the timing and audio checks. A new encode can change pixels slightly. Compare the lossless source layers when exact identity matters. Review the join at speed, seek into the second half and play through the last frame.
