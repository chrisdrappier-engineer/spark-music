# Our data's genres, mapped to Lena & Peterson's 60 musics

Lena & Peterson (2008) study 60 US "musics" at the *genre* level: a
community with its own scene and trajectory. Their online supplement lists
3–5 prime sources for each one: encyclopedias, scholarship,
autobiographies and participants' writing. That supplement is our
bibliography for the whole dataset, not just two pilots.

- Supplement (archived): http://web.archive.org/web/20100711091313/http://www2.asanet.org/journals/asr/2008/lena08.pdf
  (a local copy is in `data/raw/papers/`, gitignored)
- **What it doesn't contain:** the stage or trajectory each music went
  through. That's in the article itself (Tables 2–4, pp. 708–711), recorded
  below for all 60.

## Trajectories by music

From Lena & Peterson (2008), *ASR* 73(5), Table 2 (p. 708), Table 3
(p. 710) and Table 4 (p. 711), read on JSTOR (stable 25472554). Facts only; the tables aren't
reproduced. Ag = Avant-garde, S = Scene-based, I = Industry-based,
T = Traditionalist.

**Avant-garde origin (40 of 60).** Only 16 went through all four forms.

| Stages reached | Musics |
|---|---|
| AgSIT (16) | BeBop Jazz, Bluegrass, Chicago Jazz, Folk Revival, Folk Rock, Gospel, Heavy Metal, Hillbilly, Honky Tonk, Old-School Rap, Punk Rock, Rockabilly, Rock-n-Roll, Salsa, Urban Blues, Western Swing |
| AgSI, no T yet (9) | Alternative Country, Disco, East Coast Gangsta Rap, Grunge Rock, Jazz Fusion, Jump Blues, Psychedelic Rock, Thrash Metal, West Coast Gangsta Rap |
| AgST, skipped I (3) | Delta Blues, DooWop, New Orleans Jazz |
| AgS only (11) | Black Metal, Country Boogie, Death Metal, Free Jazz, Garage, Grindcore, Hard Bop, House, Jungle, South Texas Polka, Techno |
| Ag only (1) | Laurel Canyon |

**Scene origin (11 of 60).**

| Stages reached | Musics |
|---|---|
| SIT (1) | Swing |
| SI (7) | Contemporary Christian, Conscious Rap, Contemporary Gospel, Humor Rap, Reggae, Soca, Tango |
| ST, skipped I (3) | Chicago Polka, Cleveland Polka, Milwaukee Polka |

**Industry origin (9 of 60).**

| Stages reached | Musics |
|---|---|
| IST (6) | Cool Jazz, Funk, Movie Cowboy, New Jack Swing, Soul, Southern Gospel |
| IS, no T yet (3) | Nashville Sound, Nu Metal, Outlaw Country |

Most of these came from a few musicians pooling work with arrangers,
producers and marketers. Six of the nine (Cool Jazz, Funk, New Jack Swing,
Soul, Southern Gospel, Nu Metal) grew up at independent labels competing
with the majors. The Nashville Sound was a by-product of an assembly-line
studio system (late 1950s on, session players and staff songwriters).
Outlaw Country was a mid-1970s reaction against it and later fed
Avant-garde movements such as Alternative Country.

Reasons the authors give for stopping short (paraphrased): the AgSI musics
may still get a Traditionalist revival (often after a 5+ year gap), or their
energy went into spawning new genres instead (Americana, techno/house/jungle,
top-40 rap, glam rock). The AgST three were shut out of the industry stage
by the racialized distribution system of the early 20th century. Most AgS
musics kept a narrow appeal on purpose (death metal is the extreme case);
Country Boogie and Hard Bop were absorbed into other genres.

**A caution from the authors** (footnote 9, p. 712): AgSIT mirrors the
story told in popular and retrospective histories, so it may be partly a
reconstructed myth. They tried to offset this by relying on sources written
close to the events. That's the same reason `reading-list.md` prefers
accounts from the time.

**Other facts from the conclusion** (pp. 712–714):
- They say every sampled music went through a Scene phase. That conflicts
  with Laurel Canyon, which Table 2 marks Avant-garde only (p. 709 says it
  never formed a cohesive scene). Treat Laurel Canyon as the exception.
- *Germinal* genres are a big break from what came before and spawn many
  near variants: Bebop led to Hard Bop and Cool Jazz, Rock-n-Roll to
  psychedelic and glam rock, Old-School Rap to Gangsta and booty rap.
- Most of the 60 arose in the second half of the 20th century. The authors
  say this may partly reflect thinner sources for earlier periods.

**Counts differ from the book.** *Banding Together* (Princeton's free sample
of chapter 1, https://assets.press.princeton.edu/chapters/s9617.pdf,
pp. 24–25) gives 51 AgSIT (8 of them scene-first) and 9 IST, with ~58%
incomplete. The article codes the same 60 as 40 Ag-origin, 11 Scene-origin
and 9 Industry-origin (16 + 1 + 6 = 23 complete paths, so 37 of 60, about
62%, are incomplete; the book's ~58% is close). The book seems to group scene-first and incomplete
paths under AgSIT. Use the article's per-music rows: they're the only
per-music labels we have.

**Access rule:** use only legitimately hosted copies (publisher samples,
author-posted, archives, libraries, JSTOR's free registered reading). Not
pirate ebook sites or unauthorized uploads. Facts and ideas from these works
are free to use with citation. Don't copy their text beyond short quotes.

**Zoom.** Their list is finer than our data's labels. Rap alone is six musics
(Old School, Conscious, East Coast Gangsta, West Coast Gangsta, Humor, New Jack
Swing). Grunge is one ("Grunge Rock"). Our labels are mostly *stream*-level
("Hip-Hop", "Metal", "Country"), so one of our labels usually covers several
of their musics.

**Not genres in their sense.** "Pop" is a chart or market, not a genre (they
say so explicitly), and so are Billboard as a whole and Harmonix "Pop" (422
tracks). Meta-genres like "Classic Rock" are the same. That data still
describes the industry stage in general; it just can't be attached to one
genre.

## Mapping

| Our label (source, songs) | Their musics it overlaps | Notes |
|---|---|---|
| Hip-Hop (Harmonix, 140) | Old School Rap, Conscious Rap, East Coast Gangsta Rap, West Coast Gangsta Rap, Humor Rap, New Jack Swing | Trajectories differ inside this label: Old School AgSIT; both Gangsta AgSI; Conscious and Humor SI; New Jack Swing IST (industry origin). Mostly later, commercial tracks. Splitting them needs per-track info (release year, artist) via MusicBrainz IDs. |
| Dance/Electronic (Harmonix, 129) | House, Techno, Garage, Jungle, Disco | Electronic dance music took its forms from DJ practice, so compare with the early-scene accounts (e.g. *Last Night a DJ Saved My Life*). |
| Country (Harmonix, 39) | Hillbilly, Honky Tonk, Western Swing, Nashville Sound, Outlaw Country, Alternative Country, Country Boogie, Movie Cowboy | Harmonix country is likely recent Nashville. Every trajectory type appears here: Hillbilly, Honky Tonk and Western Swing are AgSIT; Alternative Country AgSI; Country Boogie AgS; Movie Cowboy IST; Nashville Sound and Outlaw Country IS. |
| Rock (Harmonix, 36) | Rock-n-Roll, Rockabilly, Psychedelic Rock, Punk Rock, Folk Rock, Laurel Canyon | Wide stream. |
| Alternative (Harmonix, 33) | Grunge Rock, Punk Rock (and the indie underground) | "Alternative" was itself an industry label of the early 1990s. |
| Metal (Harmonix, 32) | Heavy Metal, Thrash Metal, Death Metal, Black Metal, Grindcore, Nu Metal | Heavy AgSIT; Thrash AgSI; Death, Black and Grindcore AgS; Nu Metal IS (industry origin). |
| R&B (Harmonix, 25) | Soul, Funk, New Jack Swing | All three IST: industry origin, often at independent labels. |
| Funk/Disco (Harmonix, 14) | Funk, Disco | |
| Grunge (Harmonix, 6) | Grunge Rock | One-to-one, but only 6 tracks. AgSI: never reached Traditionalist. |
| Blues (Harmonix 2; SALAMI some) | Delta Blues, Urban Blues, Jump Blues | |
| Reggaeton (Harmonix, 15), Prog (5) | none | Not in their 60. |
| jazz (SALAMI, 210) | New Orleans Jazz, Chicago Jazz, Swing, BeBop, Cool Jazz, Hard Bop, Free Jazz, Jazz Fusion | The best-covered stream in their list. SALAMI has no years or substyles, so these can't be split yet. |
| world (SALAMI, 179) | Salsa, Tango, Soca, Reggae, polkas (Chicago, Cleveland, Milwaukee, South Texas) | SALAMI "world" is much broader than their US-centred list. |
| popular (SALAMI, 262) | many | Mixed; SALAMI's GENRE column (Codaich subset) can narrow some. |
| live (SALAMI, 442) | many | Taped concerts (Live Music Archive): closest thing we have to scene-stage *performance* data, whatever the genre. |
| classical (SALAMI, 160) | none | Outside their scope (non-commercial art music). |
| Billboard 1958–1991 (742) | many, mostly at the industry stage | Hot 100 = chart, not genre. Best used by decade. |

## Harmonix by release year (MusicBrainz probe)

`tools/probe_musicbrainz.py` found a first-release year for 907 of 912
Harmonix tracks (CC0 core data only; aggregates in
`data/musicbrainz_summary.json`, per-track rows gitignored). The year is the
earliest across the Harmonix ID and a title+artist search, which corrected
26 reissue dates (e.g. a 1995 compilation date for a 1971 single).

| Harmonix label | Tracks | Median year | Spread (min, quartiles, max) | What that means for stage |
|---|---|---|---|---|
| Pop | 422 | 2009 | 1969 · 2008 · 2009 · 2011 · 2013 | Chart music, not a genre. |
| Hip-Hop | 140 | 2009 | 1980 · 2006 · 2009 · 2010 · 2012 | 17 tracks before 1995, 123 after. The 1980s handful (Kurtis Blow, Afrika Bambaataa, Run-D.M.C.) is Old-School Rap's industry years; the rest postdate all six of their rap musics. |
| Dance/Electronic | 129 | 2009 | 1981 · 2008 · 2009 · 2011 · 2012 | Almost all post-2000 commercial dance, well after House/Techno/Jungle's scene years. |
| Country | 39 | 2010 | 2005 · 2009 · 2010 · 2011 · 2012 | All 2005+. Current Nashville, none of their country musics' formative years. |
| Rock | 36 | 2006 | 1981 · 2001 · 2006 · 2008 · 2012 | Mostly 2000s. |
| Alternative | 33 | 2006 | 1988 · 1997 · 2006 · 2008 · 2012 | |
| Metal | 32 | 1990 | 1980 · 1984 · 1990 · 2007 · 2010 | 14 from the 1980s (Judas Priest, Iron Maiden, Megadeth): Heavy and Thrash Metal's industry years. |
| R&B | 25 | 2007 | 1988 · 2003 · 2007 · 2008 · 2012 | Mostly 2000s; New Jack Swing years (late 1980s–early 1990s) barely present. |
| Reggaeton | 15 | 2005 | 1973 · 2001 · 2005 · 2007 · 2010 | Mislabelled: mostly Jamaican reggae and dancehall (7 of 15 artists from Jamaica), closer to their Reggae (SI). |
| Funk/Disco | 14 | 1979 | 1970 · 1977 · 1979 · 1982 · 1986 | Funk and Disco's industry years. |
| Classic Rock | 8 | 1968 | 1967 · 1967 · 1968 · 1971 · 1972 | Late-1960s rock. |
| Grunge | 6 | 1992 | 1991 · 1991 · 1992 · 1998 · 2009 | Five from 1991–94 (Pearl Jam, Soundgarden, Screaming Trees): grunge's industry stage exactly. |

**What this tells us:**
- Harmonix is mostly 2005–2012 commercial music. Measured against Lena &
  Peterson, nearly all of it is *industry-stage or later*, and most of it
  postdates the 60 musics' formative years entirely. It says almost
  nothing about Avant-garde or Scene-stage form.
- Small, clean industry-stage slices do exist: 1980s metal (14), 1970s–80s
  funk/disco (14), early-1990s grunge (5), 1980s hip-hop (~7).
- For the Scene stage, SALAMI's *live* recordings (442) remain the only
  candidate, and they have no years.
- Artist origin cities are birthplaces or founding places, which is too
  coarse to split East Coast from West Coast Gangsta Rap by itself.

## Wikidata genres for Billboard and Harmonix

`tools/probe_wikidata.py` attaches Wikidata genres (CC0) to all 1,654 songs
and maps the genre names onto the 60 musics (aggregates in
`data/wikidata_genre_summary.json`; per-song rows gitignored). Artists were
found for 701 of 742 Billboard songs (by name) and 902 of 912 Harmonix
tracks (by MusicBrainz artist ID).

**Two levels, very different reliability:**
- **Song-level** genres (Wikidata has a genre on the song itself): 344
  Billboard and 622 Harmonix songs. These are specific to the recording.
- **Artist-level** genres stand in for the rest. They cover a whole career,
  so they mislabel individual songs: Johnny Cash's 1958 single picks up
  "outlaw country" (a 1970s genre), James Brown's 1967 hits pick up
  "doo-wop", Kid Cudi's rap picks up "grunge". Treat artist-level counts as
  rough.

Most genre names don't map to any of the 60 musics, because Wikidata uses
broad or newer labels ("pop music", "rock music", "contemporary R&B",
"dance-pop", "Southern hip-hop", "crunk"). Mapped songs: 270 Billboard
(102 song-level), 169 Harmonix (91 song-level).

**Song-level matches only** (the trustworthy part):

| Music | Billboard | Harmonix | Where they fall |
|---|---|---|---|
| Soul | 28 | 9 | Billboard 1960s–70s |
| Disco | 14 | 11 | Billboard 1970s; Harmonix Funk/Disco and Dance |
| Funk | 15 | 9 | Billboard 1970s–80s |
| House | 0 | 21 | Harmonix Pop and Dance, 2000s+ |
| Rock-n-Roll | 15 | 0 | Billboard 1950s–60s |
| Folk Rock | 15 | 1 | Billboard 1960s–70s |
| Heavy Metal / Thrash | 3 | 9 | Mostly Harmonix Metal |
| Psychedelic Rock | 3 | 6 | Billboard 1960s; Harmonix Classic Rock |
| Reggae | 1 | 7 | Harmonix Pop and "Reggaeton" |
| Grunge Rock | 0 | 4 | Harmonix Grunge |
| New Jack Swing | 2 | 3 | |
| Rap musics (all six) | 0 | 6 | 1 Old-School, 2 East Coast, 1 West Coast, 1 coast unknown, plus NJS above |
| Everything else | ≤ 2 each | ≤ 1 each | Bluegrass, DooWop, Garage, Nashville Sound, Rockabilly, Jazz Fusion, Gospel, Salsa, Soca… |

**What this tells us:**
- Billboard fills the pre-1995 gap for the **Black-pop and rock streams**:
  soul, funk, disco, rock-n-roll and folk rock each have 15–37 songs with
  dates *and* bar-level form. Those are all in their industry years, as
  expected for a chart.
- **Rap stays thin** in both sources: 6 song-level matches across the six
  rap musics. Wikidata mostly tags rap songs "hip-hop" or "pop rap", which
  doesn't split by music.
- **Country barely maps**: Wikidata says "country music" or "country pop",
  rarely honky-tonk or Nashville Sound. All 39 Harmonix country tracks map
  to nothing.
- So genre-level form statistics are realistic for about five musics (Soul,
  Funk, Disco, Rock-n-Roll, Folk Rock; House with Harmonix), all at the
  industry stage. Everything else would rest on a handful of songs.

## Their musics with no data from us (yet)

Bluegrass, Gospel, Contemporary Gospel, Southern Gospel, Contemporary
Christian, DooWop, Folk Revival, the four polkas, Soca, Tango, Salsa (only via
SALAMI "world"), Movie Cowboy, Western Swing. These
still have sources, just no form statistics to compare against.

## How to use this

1. **Stage labels.** Done for all 60 (above).
2. **Prioritize** by data: rap musics, electronic dance musics, metal
   musics, grunge, then jazz.
3. **Per music:** start with the supplement's prime sources (often
   scholarly), then add accounts from the time (zines, local papers, flyers;
   see `reading-list.md` for the rap and grunge examples), and code claims
   as described there.
