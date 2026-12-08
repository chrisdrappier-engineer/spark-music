# Our data's genres, mapped to Lena & Peterson's 60 musics

Lena & Peterson (2008) study 60 US "musics" at the *genre* level: a
community with its own scene and trajectory. Their online supplement lists
3–5 prime sources for each one: encyclopedias, scholarship,
autobiographies and participants' writing. That supplement is our
bibliography for the whole dataset, not just two pilots.

- Supplement (archived): http://web.archive.org/web/20100711091313/http://www2.asanet.org/journals/asr/2008/lena08.pdf
  (a local copy is in `data/raw/papers/`, gitignored)
- **What it doesn't contain:** the stage or trajectory each music went
  through. That's in the article's later pages (706–718, missing from our
  copy) and in chapter 3 of Lena's book *Banding Together* (Princeton, 2012).

**What we know so far** (from Princeton's free sample of chapter 1 of
*Banding Together*, https://assets.press.princeton.edu/chapters/s9617.pdf,
pp. 24–25, paraphrased):
- 51 of the 60 musics follow the AgSIT trajectory (Avant-garde → Scene →
  Industry → Traditionalist). Eight of those are a variant that started as a
  Scene, with no Avant-garde phase.
- 9 started as Industry-based, then grew Scene and Traditionalist forms (IST).
- About 58% never passed through every form on their path. Lena gives three
  causes: absorption into other styles, racist exclusion, and factors that
  stop a scene from reaching new audiences.
- Named examples: bluegrass, bebop and rap are full AgSIT. Grunge rock is AgSI
  (no Traditionalist form; absorbed). Laurel Canyon, house, techno, New Orleans
  jazz, South Texas polka and tango are discussed as incomplete. Gospel and
  funk illustrate the trajectories (which one each follows isn't stated in the
  sample).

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
| Hip-Hop (Harmonix, 140) | Old School Rap, Conscious Rap, East Coast Gangsta Rap, West Coast Gangsta Rap, Humor Rap, New Jack Swing | Mostly later, commercial tracks. Splitting them needs per-track info (release year, artist) via MusicBrainz IDs. |
| Dance/Electronic (Harmonix, 129) | House, Techno, Garage, Jungle, Disco | Electronic dance music took its forms from DJ practice, so compare with the early-scene accounts (e.g. *Last Night a DJ Saved My Life*). |
| Country (Harmonix, 39) | Hillbilly, Honky Tonk, Western Swing, Nashville Sound, Outlaw Country, Alternative Country, Country Boogie, Movie Cowboy | Harmonix country is likely recent Nashville. |
| Rock (Harmonix, 36) | Rock-n-Roll, Rockabilly, Psychedelic Rock, Punk Rock, Folk Rock, Laurel Canyon | Wide stream. |
| Alternative (Harmonix, 33) | Grunge Rock, Punk Rock (and the indie underground) | "Alternative" was itself an industry label of the early 1990s. |
| Metal (Harmonix, 32) | Heavy Metal, Thrash Metal, Death Metal, Black Metal, Grindcore, Nu Metal | |
| R&B (Harmonix, 25) | Soul, Funk, New Jack Swing | |
| Funk/Disco (Harmonix, 14) | Funk, Disco | |
| Grunge (Harmonix, 6) | Grunge Rock | One-to-one, but only 6 tracks. |
| Blues (Harmonix 2; SALAMI some) | Delta Blues, Urban Blues, Jump Blues | |
| Reggaeton (Harmonix, 15), Prog (5) | none | Not in their 60. |
| jazz (SALAMI, 210) | New Orleans Jazz, Chicago Jazz, Swing, BeBop, Cool Jazz, Hard Bop, Free Jazz, Jazz Fusion | The best-covered stream in their list. SALAMI has no years or substyles, so these can't be split yet. |
| world (SALAMI, 179) | Salsa, Tango, Soca, Reggae, polkas (Chicago, Cleveland, Milwaukee, South Texas) | SALAMI "world" is much broader than their US-centred list. |
| popular (SALAMI, 262) | many | Mixed; SALAMI's GENRE column (Codaich subset) can narrow some. |
| live (SALAMI, 442) | many | Taped concerts (Live Music Archive): closest thing we have to scene-stage *performance* data, whatever the genre. |
| classical (SALAMI, 160) | none | Outside their scope (non-commercial art music). |
| Billboard 1958–1991 (742) | many, mostly at the industry stage | Hot 100 = chart, not genre. Best used by decade. |

## Their musics with no data from us (yet)

Bluegrass, Gospel, Contemporary Gospel, Southern Gospel, Contemporary
Christian, DooWop, Folk Revival, the four polkas, Soca, Tango, Salsa (only via
SALAMI "world"), Movie Cowboy, Western Swing. These
still have sources, just no form statistics to compare against.

## How to use this

1. **Stage labels.** Get pages 706–718 of the article or *Banding Together*
   to find which stages and trajectory each of the 60 went through.
2. **Prioritize** by data: rap musics, electronic dance musics, metal
   musics, grunge, then jazz.
3. **Per music:** start with the supplement's prime sources (often
   scholarly), then add accounts from the time (zines, local papers, flyers;
   see `reading-list.md` for the rap and grunge examples), and code claims
   as described there.
