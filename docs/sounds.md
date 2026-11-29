# Sounds library

Three scenes in the app (Sleep, Focus, Calm). Each plays a noise the app makes itself, plus tracks from this library.

## How it works
- Table `sound_tracks` (migrations 0021, 0022). `GET /v1/sounds` lists live tracks for the signed-in account, in `sort` order (the home screen shows them in that order).
- A premium track is `locked` for a free account (when the paywall is on) and its `url` is **not sent**. The file itself sits at a public address, so an address that leaks can still be played; keep premium files at unguessable names.
- Tracks are loaded with `python -m astrodaily.tools.import_sounds <file.json>` (`--check` to validate only). Tracks removed from the file are marked `retired`.
- On Railway the start command loads the library from `SOUNDS_IMPORT_URL` (the raw address of `audio/sounds-import.json` on `main`) after the migrations. To add a track: put the file under `audio/`, add its row to `audio/sounds-import.json` and its licence record to `audio/tracks.json`, push. A failed import is only logged; the API still starts.
- The audio files are hosted outside this service (the separate audio repo / storage). The app streams them.

## Licences accepted
`CC0`, `CC-BY-3.0`, `CC-BY-4.0` (credit line required, shown in the app), `commissioned`, `licensed`.
Rejected on import: CC BY-NC, CC BY-ND, and "free for personal use" terms, because the app is paid.
Not usable: BBC Sound Effects archive (RemArc, no commercial use). Pixabay sounds: not redistributable as standalone files, so avoided.
Recordings of Navagraha kritis have no free licence found: commission or license them.

## File format
A JSON list of `{slug, scene, art?, title_en, title_hi, url (https), premium, licence, source_url, credit?, sort?}`.
`art` is the picture the app draws for the track: `rain`, `ocean`, `forest`, `fire` or `nature` (default). Each track is its own card on the Sounds home, locked when Premium.
Keep the Freesound (or other) page in `source_url` so each file can be traced to its licence.
