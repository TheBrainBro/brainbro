# Audio

Recordings are items of their own (`kind: "audio"`), with a player in their card, in the
viewer and on boards: play and pause, the recording's waveform filling up as it plays (click
or drag on it to go there, arrows skip 5 seconds), the time and the speed (1×, 1.5×, 2×).
Starting one recording pauses any other. Their name is their title, like files, and they can be renamed and
captioned in the viewer.

## Where they come from

- **Uploads**: an audio file pasted, dropped, picked or shared, from the app or the API.
- **Telegram**: audio and voice messages sent or forwarded to the bot (see
  [Telegram](telegram.md)).
- **Voice notes**: *Voice note* under the capture box in the inbox, or *Record* on the
  phone's quick capture (`/capture`). *Stop* keeps it, *Cancel* throws it away. It is
  uploaded like any capture: if that fails, its card stays with *Retry*, so the recording is
  never lost. Browsers only give the microphone to secure pages, so the button only shows on
  HTTPS (or `localhost`).

## Telling audio apart

What a file is comes from its content, never its name (`apps.items.uploads`). MP3, Ogg
(Opus, Vorbis), WAV, FLAC, M4A and AAC are audio. Browsers record in WebM (Chrome, Firefox)
or MP4 (Safari), which libmagic names as video whatever they hold: those are audio when
their own track list (`apps.items.audio`) has an audio track and no video one. Videos stay
files, played in the viewer.

The stored type is the one browsers play (`audio/x-wav` is kept as `audio/wav`, a WebM
recording as `audio/webm`). Files are served as downloads like every upload, in parts when
the player asks for a range (`apps.items.ranges`).

The waveform is drawn in the browser (`items/waveform.ts`): the file is fetched once per page,
when its player comes near the screen, and decoded at a low sample rate into 64 bars. Files
over 20 MB play without one. Decoding also gives the real length.

Browsers record WebM without its length (Chrome writes a Duration of 0), and without it a
player can't show it or seek. `items/webm.ts` writes it in: voice notes get it when they are
recorded, and recordings saved without it play from a copy that has it, made from the bytes
fetched for the waveform (unless Play came first).

Audio and voice messages that Telegram saved as files before this became audio items in
migration `0015_audio_items`. Recordings in a WebM or MP4 container stay files.

## Searching recordings

Search for spoken words in the global search palette. Select a timestamp to play from
that occurrence. While search inside files is on, the extractor transcribes existing recordings and new captures locally.
See [Search](search.md) for supported formats and limits.
Connected assistants read what is said in a recording too (see [MCP](mcp.md)).
