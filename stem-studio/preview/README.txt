STEM STUDIO   /   THE GILBERT COLLECTIVE   /   PREVIEW 5.1

Existing Windows installations: close Studio and run the one-time Stem Studio
Update executable from the Gilbert Collective public release. This connects
Studio to the approved update feed. Then use Check for updates in the left
sidebar, confirm Install & restart, and reuse your normal desktop shortcut.
Updates verify SHA-256 file hashes and smoke-test the incoming Qt workspace
before applying; Restore backup restores the previous application files.
The installed Python runtime, Torch/CUDA, models, recordings and personal
projects remain in place. Keep copies of projects before updating.

Use the main workspace for the new controls. Classic remains available.
Choose Output at the bottom for headphones or speakers. Changing devices
stops playback. The next play uses your selection.

Mastering Studio (main Qt workspace)
Open audio, choose Volume Only, and save a new copy. Default -9 LUFS with
a -1 dBTP ceiling and linked, oversampled look-ahead limiting on. The
limiter works on transient peaks instead of reducing the whole recording
for one peak. Turn it off for strictly constant gain and a safe ceiling.
A bounded extra gain pass helps reach the loudness target; very dynamic
material may still fall short. The measured result is always displayed.
Volume Only does not apply any EQ, compression or cleanup effects. Select
Peak or Manual mode for other gain methods. Other presets are optional.
Graphic and parametric EQ, compression, bass, width, balance, hum, noise
reduction, experimental de-clip, edge silence trim, fades, and undo/redo
operate on the current settings; save/load one custom preset locally.
Render / measure makes a disk-backed master; Original/Master plays up to
30 seconds from Preview start through the selected Studio output device.
Level-matched A/B uses excerpt RMS and attenuates the louder preview only.
Preview renders the actual master first, rather than applying effects
live; settings changes require a fresh render. Spectrum shows relative
shape, not calibrated loudness; integrated LUFS, dBTP, sample peak, RMS,
LRA and crest are separately measured. Master output is 24-bit WAV by
default, or 320 kbps MP3, 24-bit FLAC, or AAC M4A. FFmpeg may resample
when the output codec requires it. Encoded files are remeasured and, if
necessary, adjusted for final peak safety; originals are never replaced.
Batch master uses the selected settings on each chosen recording. Stop
after current file cancels remaining files only. Keep enough free space
for a few temporary float WAVs (about 1.2 GB each per hour at 44.1 kHz
stereo). Everything runs locally without AI or a GPU. Listen and adjust
the optional effects to taste; de-clip cannot restore missing information.

Dance Editor
Drag to select a region and preview a splice before committing. Cuts
preserve seconds per screen. Fit or Fit selection adjusts the view.
The duration display separates cut time from tempo changes. Inspector
contains optional overlap crossfade, markers, target duration and BPM,
pitch, rehearsal counts, export naming, project history and recovery.
Use Analyze beats first, correct the native BPM if needed, or measure
the edited recording. Detected BPM and ranges are estimates. Restore cut
rewinds history to before that cut, including any later changes. Redo
remains available until a new edit. Autosaves are per original file.
Edit stems together takes aligned WAVs matching the original length and
applies edit decisions to copies for the mixer. Separate tempo stretching
can introduce small phase differences. Check the resulting mix by ear.

Mixer
A and B feed FX 1 and FX 2. Open FX for EQ, dynamics, pre-fader switches
and volume/send automation. Add points at the playback cursor. Two or
more points interpolate. Clear a curve to return to manual control.
Click a meter to reset the clip light. Double-click knobs and faders to
reset. Groups reveals subgroup strips. Presets apply in channel order.
Save a mix session to retain source references and automation. Export mix
uses the same processor as monitoring. To Dance creates a new WAV and
opens it in Dance Editor. Aligned WAV exports dry tracks. Mix duration
ends with the longest input, so leave room for delay and reverb tails.
Delay sync uses a single BPM. Heavy processing can cause live dropouts.

AI Separation
Studio HQ produces four stems. The six-stem preset is experimental.
Auto uses CUDA when available and otherwise chooses CPU. Verify / download
checks the selected model against the official file hash prefixes. Get all
prepares all supported checkpoints. Resume depends on server range support.
Models stay in the existing StemStudio/AIModels cache. Try Test 60 s first.
Automatic memory management is always enabled for separation. Long recordings
are decoded to disk and processed in sections up to about five minutes, with
two seconds of surrounding context and a two-second crossfade at boundaries.
The size is selected using available RAM and Windows commit capacity; insufficient
memory triggers smaller sections automatically. CUDA memory errors may reduce
the internal segment size or, only if needed, fall back to CPU. Your model and
quality passes are retained. Select the same source and settings again to resume
completed sections; changing settings creates a fresh job. Unfinished checkpoints
use disk space under the destination _work folder; successful completion removes
them. Allow free disk space for the decoded recording, checkpoint stems, and the
final stems. Float WAV avoids independent level rescaling; peaks may exceed 0 dBFS,
so check mixer headroom before exporting to a compressed format.
Progress is estimated from the current recording section. The full files have
the decoded recording's exact frame count; any model output with inconsistent
lengths is rejected. Section-based processing can change separation slightly near
boundaries. This update does not change drivers or install GPU packages, and the
private GitHub release still requires downloading the update archive.
Real recordings, sound devices and GPU performance vary by machine.

Preview 5.2: Mastering waveform seek, zoom, streamed playback and sample render (10/30/60/300 seconds or selected range, max 300 seconds). Sample gain estimates full-recording loudness; full master may differ. Graphical 8-band EQ and compressor curve in Mastering. Restoration click-to-seek.

Preview 5.3: Audio Downloader is first in the Qt navigation. Use Install / update engine once, paste authorized media links, then inspect or download. MP3, WAV, FLAC and M4A; optional playlist and time range. The downloader engine installs in StemStudio/Downloader, separate from PyTorch and AI models. The engine setup attempts to install a verified Deno executable locally if no supported JavaScript runtime (Deno or Node) is found; install Deno separately if the log requests one. No live third-party site is guaranteed to work.

Preview 5.4: Full recording is the selected default in Audio Downloader; choose Custom time range to reveal start/end fields. Visible checkbox indicators across Qt, plus an explicit permission confirmation button.
