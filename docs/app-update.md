# App updates

The Android app asks `GET /v1/app/update?platform=android&build=N` which kind of Google Play in-app update it should show.
The answer is `{"mode": "none" | "soft" | "hard"}`. The endpoint is public, rate limited and uses no database.

| Setting | Value | Effect |
|---|---|---|
| `UPDATE_SOFT_BELOW` | a build number | Builds below it are offered a flexible update (at most once in 3 days). |
| `UPDATE_HARD_BELOW` | a build number | Builds below it must update before the app can be used. |
| `UPDATE_HARD_BUILDS` | build numbers, comma separated | Exactly these builds must update. |

All three are off by default. An empty or malformed value is off and logs a warning; in `UPDATE_HARD_BUILDS` one bad entry
turns off the whole list. Hard wins over soft. Other platforms always get `none`.

The build number is the part after `+` in the app's version (`1.0.0+20` is build 20).

- **Builds before 20 do not ask**, so no value here reaches them.
- **Raise a value only after the new version is fully rolled out on Play.** A phone that Play has no update for opens the
  app normally, so during a partial rollout only part of the people would be asked.
- The app fails open: if the server cannot be reached, or Play has no update for the phone, the app opens as usual.
