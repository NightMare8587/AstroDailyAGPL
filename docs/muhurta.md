# Muhurta: good days and times for a task (status: built 2026-11-29, draft until a Jyotish reviewer signs off)

A paying feature. `GET /v1/me/muhurta?task=&start=&days=` (402 for a free account) returns, for each day, a rating
(`best`, `good`, `okay`, `avoid`), the best time windows with the reasons that make them good, or the reasons the day is
avoided. The task ids are `travel`, `business`, `vehicle`, `housewarming` and `property`. Place: the person's home city, else their birth place. Code:
`astrodaily/calc/muhurta.py`.

## One day in full
`GET /v1/me/muhurta/day?task=&date=` returns, for the page's chosen day: the tithi, paksha and nakshatra, the 16 choghadiya
slots (8 by day, 8 by night, each good, fair or bad, with a one-line meaning), Rahu Kaal, Yamaganda, Gulika Kaal and Abhijit,
the 15 daytime muhurtas, and the task's verdict for that day. The app works out "now" from the slot times.

- **Choghadiya meanings** (`CHOGHADIYA_MEANING`) are short draft wording of the common convention (Amrit, Shubh, Labh good; Char
  fair; Udveg, Kaal, Rog bad). Conventions vary by region.
- **The 15 muhurtas** (`DAY_MUHURTAS`) split sunrise to sunset into 15 equal parts. **The list is Drik Panchang's** (its "Do
  Ghati Muhurat" page, read 2026-11-29, chosen by the product owner on 2026-11-29): Rudra, Uraga, Mitra, Pitara, Vasu, Ambu,
  Vishwedeva, Vidhi, Brahma, Indra, Indragni, Daitya, Varuna, Aryama, Bhaga. Rudra, Uraga, Pitara, Indragni, Daitya and
  Bhaga are inauspicious, the other nine auspicious. Drik states no weekday exceptions and cites no text, so none are
  applied. **The sources disagree**: Wikipedia and the ISKCON astro tables have Ahi, Pitru, Varaha, Satamukhi, Puruhuta,
  Vahini and Naktancara in slots 2, 4, 6, 9, 10, 11 and 12 and mark Vidhi poor on Monday and Friday and Aryaman poor on
  Sunday; the Atharvaveda-Jyotisha list as quoted by Kane differs again and puts Abhijit 8th; Praśna Mārga (Raman) and
  Muhurta Cintamani 6.54 give other weekday exclusions. No source gave a deity or a use for each muhurta, so none is shown.
  Abhijit is still shown under special times, at the same hour as the 8th slot, except on Wednesday, when it is left out
  (Drik Panchang: "not suitable on Wednesday as it forms a malefic Muhurta"; astromedha: many schools do not count it that
  day).

## Tasks
Travel (start a journey), business (start a job or business, sign a deal), vehicle, housewarming (Griha Pravesh) and
property (buy or register). "Housewarming" and "property" are separate because their rules differ.

## How it works
Every 15 minutes between sunrise and sunset is checked. A step is **ruled out** by a ban (below) or by a bad part of the
day: Rahu Kaal, Yamaganda, Gulika, or a Rog, Kaal or Udveg choghadiya. The steps left score one point each for a
favourable weekday, tithi, nakshatra and choghadiya (Amrit, Shubh or Labh). A day is `best` at 3 or 4 points, `good` at 2,
`okay` at 0 or 1, and `avoid` when no step is left. Windows are the stretches of steps at the day's best score, at least
30 minutes, up to three. Nothing uses the person's own chart.

## The rule sets (only what two or more sources agreed on)
| | Favourable weekdays | Avoided weekdays | Favourable nakshatras | Nakshatra required | Other bans |
|---|---|---|---|---|---|
| Travel | Wed, Thu, Fri | Tue, Sat | Ashwini, Mrigashira, Punarvasu, Pushya, Hasta, Anuradha, Shravana, Dhanishta, Revati | no | Rikta tithis, Pitru Paksha |
| Business | Wed, Thu, Fri | Tue | Rohini, Pushya, Hasta, Chitra, Swati, Mrigashira, Anuradha, Revati | no | Rikta tithis, Pitru Paksha |
| Vehicle | Wed, Thu, Fri | Tue, Sat | Ashwini, Mrigashira, Punarvasu, Pushya, Hasta, Chitra, Anuradha, Shravana, Dhanishta, Revati | yes | Rikta tithis, adhika month, Pitru Paksha |
| Housewarming | Wed, Thu, Fri | Sun, Tue | Rohini, Mrigashira, Uttara Phalguni, Chitra, Anuradha, Uttara Ashadha, Uttara Bhadrapada, Revati | yes | Rikta tithis, adhika month, Chaturmas, Kharmas, Venus or Jupiter set |
| Property | Wed, Thu, Fri | Tue, Sat | Rohini, Uttara Phalguni, Uttara Ashadha, Uttara Bhadrapada, Mrigashira, Anuradha, Revati, Punarvasu, Mula, Purva Ashadha, Purva Bhadrapada | yes | Rikta tithis, adhika month, Pitru Paksha |

For all tasks: Amavasya is avoided; favourable tithis are Shukla Dwitiya, Tritiya, Panchami, Saptami and Dashami. Rikta
tithis are the 4th, 9th and 14th of either paksha. Pitru Paksha is the dark half of Bhadrapada (amanta). Chaturmas runs from
Ashadha Shukla Ekadashi to Kartika Shukla Ekadashi. Kharmas is the Sun in sidereal Sagittarius or Pisces. "Set" means within
10 degrees of the Sun for Venus and 11 degrees for Jupiter (the usual combustion limits; not from the sources below).
"Nakshatra required" follows Drik Panchang, which marks a day unavailable when no auspicious nakshatra is running.

## Sources (read 2026-11-29; a research pass, not classical texts)
Drik Panchang vehicle, griha pravesh and property pages (they show only per-day labels, no rule lists; there is no travel
or documents page); dekhopanchang.com (travel, business, vehicle, property); astromedha.in (vehicle, griha pravesh,
property); epanchang.com and hindu-blog.com (travel, business, griha pravesh); vedicfeed.com (business). Most name no
author or text. No classical text could be read.

## Where the sources disagree (and what was decided)
- Weekdays: a day counts as favourable or avoided only where at least two sources agree. Business has no avoided weekday
  (only vedicfeed says Tue and Sat). Housewarming avoids Sunday and Tuesday (Drik labels both "Prohibited Weekday for Griha Pravesh" on every such date
  in 2026; Saturday is available on Drik and avoided by astromedha).
- Nakshatras: each list keeps nakshatras named by two or more sources. Names from one source only are left out:
  Swati, Rohini, Shatabhisha, Jyeshtha for vehicles (Drik only), Bharani, Krittika, Ardra, Ashlesha, Jyeshtha, Mula as
  "avoid" for travel (dekhopanchang only).
- Tithis: the sources give overlapping but different lists. Only Dwitiya, Tritiya, Panchami, Saptami and Dashami are
  counted as favourable, and only Rikta and Amavasya are banned, where two sources agree (not for business, where no
  source names Rikta).

## Left out on purpose (one source or none)
Bhadra (Vishti karana; only astromedha says to avoid it for vehicles, property and housewarming, and Drik allows vehicle
buying during it), Panchak, Vyatipata and Vaidhriti, eclipses and their Sutak, Mercury retrograde, direction of travel
(Nivas Shool), lagna, Abhijit as a preference, nights (only daylight is used), months for business and housewarming
(Vaishakha, Jyeshtha, Magha, Phalguna), and Vriddha and Shishu stages of Venus and Jupiter. **Chandra bala and Tara bala
(the person's own Moon sign and birth star) are not used**: no source gave a rule for any of these four tasks.

## Checked against
Drik Panchang vehicle buying, New Delhi, December 2026 (the page text was read only to early October; later months came
from a model's summary of the page): Drik shows 3, 4, 6, 13, 14, 23, 30 and 31 December as available. This engine allows
3, 4, 14, 23, 30 and 31 as well. It rules out 6 (Swati, named only by Drik) and 13 (the only open stretch is late
afternoon, after an evening Rikta tithi, and this engine uses daylight only). It also allows 20 (Ashwini, named by
astromedha and dekhopanchang but not by Drik) and 25 (Punarvasu all day; Drik calls its muhurat "too late in the night"
for a reason not found). All of Drik's prohibited weekdays and tithis are ruled out here too. This is pinned in
`tests/test_muhurta.py`.

## Review of 2026-11-29 (a reviewer's notes, checked against a second source before anything was changed)
Changed: travel now accepts Pushya, Shravana and Dhanishta (dekhopanchang and astrobix both list them); housewarming
avoids Sunday (Drik Panchang); Abhijit is not shown on Wednesday (Drik Panchang, astromedha).

Not changed, with the reason:
- Travel: avoid the 6th, 8th and 12th tithis, Shukla Pratipada, Purnima and Amavasya. Only the reviewer's reading of
  Muhurta Cintamani 11.9 says so. Astrobix and dekhopanchang give no such rule (dekhopanchang bans only Rikta) and a
  Char Dham guide calls Purnima one of the most auspicious tithis for a pilgrimage. Needs a printed edition.
- Travel by direction (Muhurta Cintamani 11.10) and the birth-star (Tara) check: real in the texts but they need the
  direction and the person's birth star, so they would be new features, not corrections.
- Business: the reviewer says Muhurta Cintamani 2.17 names Rikta tithis and Tuesday for trade. Not confirmed by a second
  source here; the current rules stay until a Jyotish reviewer rules on them.
- Vehicle purchase versus a first journey in the vehicle, and the property rule set (the reviewer says Drik prefers
  Thursday and Friday and lists Mula, Purva Ashadha, Punarvasu and Purva Bhadrapada). Property has not been compared
  with Drik yet.
- Weekday exclusions for the 15 muhurtas as given in Muhurta Cintamani 6.54 and Narada Samhita 9; the list in use is Drik's,
  which has none.
- (Done later the same day: exact start and end times, and the event place; see "Added 2026-11-29" below.)

The day rating is the app's own indicative score, and Choghadiya is a regional tradition (mainly western India), not a
rule of the classical texts. The app says so under the Muhurta page.

## Added 2026-11-29 (from the reviewer's list), each checked against a second source
- **Exact times.** The day is cut wherever the tithi, nakshatra, Sun's sign, a choghadiya, Rahu Kaal, Yamaganda or Gulika
  changes (so a window can end the minute Hasta ends, 10:23 on 4 Dec 2026) and each stretch is checked once. Windows are
  shown to the minute: the start rounds up, the end rounds down, so a window never reaches into a stretch that was not
  checked.
- **Event place.** `place_id` (any city in the places table) on `GET /v1/me/muhurta` and `/me/muhurta/day`; without it the
  home city, then the birth place. Sunrise, sunset, the panchang and the date all follow that place.
- **Travel by direction (Disha Shool).** Optional `direction` (east, south, west, north). The weekday and direction table is
  Monday and Saturday east, Thursday south, Sunday and Friday west, Tuesday and Wednesday north. Sources: astromedha and
  vedicbirth give the whole table, dekhopanchang the East-Saturday, South-Thursday and West-Sunday examples, and the
  reviewer's reading of Muhurta Cintamani 11.10 matches. Disagreement: dekhopanchang also says Wednesday is safe in every
  direction; the table keeps Wednesday north (astromedha, vedicbirth). Sources say the rule matters mainly for long or new
  journeys. The nakshatra-by-direction pairs of Muhurta Cintamani (Jyeshtha with east, Rohini with west) have no second
  source and are not used.
- **Tara Bala for travel.** When the person's birth time is known, the Moon's nakshatra is counted from the birth star in
  nines and the 1st (Janma), 3rd (Vipat), 5th (Pratyak) and 7th (Naidhana or Vadha) are ruled out for travel only. Sources:
  dekhopanchang's travel module and Muhurta Cintamani 11.8 (as quoted by the reviewer). Janma is disputed in general
  (one source calls it neutral, another says avoid it for travel); it is ruled out because both travel sources do. Tara
  Bala is not used for the other tasks (no source gave it for them). Chandra Bala is not used.
- **Business.** Rikta tithis are now avoided (Muhurta Cintamani 2.17 as quoted by the reviewer and one more site; Drik
  Panchang's shop-opening page names no tithi rule) and so is Tuesday (the same text, several sites, and Drik Panchang
  tags Mangalavara, Tuesday, as a negative on its shop-opening slots). Saturday is not avoided: the reviewer's text does
  not say so and only some sites do.
- **Property compared with Drik Panchang** (December 2026, New Delhi, summary of the page): Drik shows 10, 11, 17, 18, 24
  and 25 December. This engine allows 10, 11, 17 and 25. Not 18 (Navami, a Rikta tithi here; Drik does not ban Rikta for
  property) and not 24 (Drik's window is 01:47 to 07:11 the next morning, before dawn; only daylight is used here). It also
  allows 3, 16, 23 and 30 December: Drik marks every Monday, Tuesday, Wednesday, Saturday and Sunday "Prohibited
  Weekday for Property Purchase" and calls Thursday and Friday the most auspicious weekdays; this engine keeps Wednesday
  favourable and does not avoid Sunday or Monday because no second source was found for that. Drik's nakshatras for
  these dates (Mula, Purva Ashadha, Punarvasu, Purva Bhadrapada, Revati) and a second list that names Mula, Purva Ashadha,
  Punarvasu, Revati, Purva Bhadrapada, Mrigashira and Anuradha agree, so Punarvasu, Mula, Purva Ashadha and Purva
  Bhadrapada were added to the property list.
- **Not done: vehicle purchase versus first drive.** Drik Panchang's page is about buying and does not separate taking
  delivery from the first drive (it only says other gentle nakshatras are also good to drive a vehicle the first time);
  dekhopanchang and astromedha had no readable vehicle page. With no second source for a different rule set the two stay
  one task.

## Pick a date (2026-12)
`GET /v1/me/datecheck?task=&date=` answers "is this date good for this?". Tasks now also include `marriage` (the Vivaha nakshatras with the general bans; it does not match two charts), `celebration`, `job` and `study` (draft rule sets, same status as the rest: a Jyotish reviewer must approve them). A free account can check the tasks in `datecheck_free_tasks` (travel, celebration, job) and gets the rating and one main reason; every other task is a 402. Premium gets all reasons, the best times and up to 3 better days in the next 30 days.
