# Places data (GeoNames) and the re-import runbook

Status: re-imported on production 2026-11-28 with spelling-tolerant Hindi search (commit `b6f8cc8`).

## What is stored
`places` (one row per GeoNames populated place in India, about 558,000) and `place_names` (normalised search names,
about 585,000). Data: GeoNames, CC BY 4.0, credited in the API response. **The app no longer shows the credit (removed on request, 2026-11-28). CC BY requires attribution somewhere reasonable, so add it to the Terms or Privacy page or an About screen before launch.**

Since build 23 also every other country: `python -m astrodaily.tools.import_geonames --world`. India's rows are never touched
by it. It loads the towns of about 1,000 people or more (`cities1000`), and Nepal and Sri Lanka in full from `NP.zip` and `LK.zip`
(10,032 and 17,856 places; Nepal without its 78,000 tiny localities, feature code PPLL, except the few that have a population).
Their district comes from `admin2Codes.txt` when GeoNames knows it. Together 193,137 places and about 415,000 names. All in one
transaction: a file that lost more than half of its places, of the world or of one of these two, is refused and changes nothing.
Only names in Latin letters and Devanagari are kept. GeoNames does not say which Devanagari names are Hindi there, so big
cities have theirs in `places/aliases.py`, and spellings Hindi does not use are searchable but not shown.
**Deploy the code before the world import, and do not roll back past it afterwards:** older server code does not limit the
search to India and would show places from everywhere to everyone.

`GET /v1/places/search` without `country` finds only India's places. With it (the person's country) it finds the whole
world's, that country's first; about three of ten lines are kept for other countries. For `country=IN` nothing is kept:
Indian places and Indian "Did you mean" suggestions fill the list first, and places abroad take the lines left over.
One exception: when the text is the whole name of a place abroad with 500,000 people or more ("dubai"), bigger than every Indian
place of that name, the biggest such place takes the last line. `/v1/places/countries` and
`/v1/places/states` serve people who do not know their birth place, each with a stand-in place (`places/stand_in.py`).
The stand-ins are read at startup and then once a day, like the names below, so restart after an import.

The biggest places come first and those without a population last. Outside India, places with the same name, state and
district are shown once.

## How Hindi search works
- The importer keeps **every** Hindi name GeoNames has for a place (up to 6, preferred first) and puts them right after
  the primary names, before the alternates, so the 16-name cap per place can never cut them off.
- `places/normalize.py` treats equivalent Devanagari spellings as one, for stored names and queries alike:
  chandrabindu and anusvara (गुड़गाँव = गुड़गांव), nasal + virama and anusvara (इन्दौर = इंदौर, मुम्बई = मुंबई), and the
  nukta (गुड़गांव = गुडगांव).
- `places/aliases.py` adds common spellings GeoNames lacks for 12 major cities (बेंगलुरु, गुड़गांव, बॉम्बे, ...). The
  first Hindi name in an entry is the one shown. An entry applies only if the English name matches, so a wrong id
  cannot rename another place.
- Search also matches `places.name_hi` directly (indexed), which covered places imported before this fix.
- A test sweeps 25 major cities by their usual Hindi spelling (25 of 25 on the real data, before and after deploy).

## Misspelled names
When nothing starts with what was typed (4 letters or more), `GET /v1/places/search` answers with places spelled almost like
it and `similar: true`; the app shows them under "Did you mean?". One mistake is allowed (a letter added, dropped, changed or
swapped with its neighbour), two from 8 letters on; closest first, then biggest. Only places with 1,000 people or more: about
22,000 names of 7,200 places, which each server process keeps in memory (and, packed, about 354,000 names from the rest of
the world, 14 MB, used only when `country` is sent). A background thread reads them at startup and then once a day (restart after a
re-import to use new names at once). Until the first read is done there are no suggestions; if a read fails the old names stay
and it is tried again after 5 minutes. Every search without a match logs one line with only `similar` or
`none`. Our own logs do not hold the typed text: it is also cut from uvicorn's access log. The hosting provider's HTTP logs
may hold the full address, with the text in it.

## Re-importing on Railway (when normalisation or aliases change)
The importer upserts in place, so saved home cities survive. Anything that changes `normalize()` needs a re-import,
because stored names were normalised with the old rules.
1. Deploy the code first (the importer in the container is the deployed one).
2. Generate a temporary key in `~/.ssh` (the Railway CLI only finds keys there) and register it:
   `ssh-keygen -t ed25519 -N "" -f ~/.ssh/astrodaily_temp_reimport` then
   `railway ssh keys add --key ~/.ssh/astrodaily_temp_reimport --name astrodaily-temp-reimport`.
3. Write the SSH config to a scratch file, not `~/.ssh/config`:
   `railway ssh config --service AstroDailyAGPL --path /some/scratch/ssh_config --alias astro-railway`. Connect with
   `ssh -F <that file> -i <key> -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile=<scratch> astro-railway`
   (first contact trusts the host key once; later calls use `StrictHostKeyChecking=yes`).
4. Record counts, then run in the background so a dropped connection cannot interrupt it:
   `nohup python -m astrodaily.tools.import_geonames --country IN > /tmp/reimport.log 2>&1 &` (about 2 minutes; the
   container has no `pgrep`, check `/proc/<pid>`).
5. Verify against the live API (the city sweep), then **remove the key**: `railway ssh keys remove <fingerprint>`,
   delete both key files, delete the scratch config and known-hosts files, and check `railway ssh keys list` is empty.
