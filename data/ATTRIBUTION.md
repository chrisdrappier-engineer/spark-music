# Data attribution

`form_stats.json` holds aggregate song-form statistics: section-label frequencies,
section lengths, label-to-label transition counts, and form patterns shared
by at least 5 songs. `tools/extract_form_stats.py` derives them from the
structure annotations below. No audio, audio features, chords, titles,
artists or per-song records are used or kept. The raw downloads live in
`data/raw/`, which is not committed.

## McGill Billboard Project, v2.0 (CC0)

Structure annotations for 890 Billboard Hot 100 chart slots, 742 distinct
songs, 1958–1991. Released under CC0. The project asks that public-facing
work cite:

- John Ashley Burgoyne, Jonathan Wild, and Ichiro Fujinaga, "An Expert Ground
  Truth Set for Audio Chord Recognition and Music Analysis," ISMIR 2011.
- John Ashley Burgoyne, "Stochastic Processes and Database-Driven Musicology,"
  PhD diss., McGill University, 2012.

https://ddmal.ca/research/The_McGill_Billboard_Project_(Chord_Analysis_Dataset)/

## SALAMI, v2.0 (CC0)

Structural annotations for about 1,400 pieces (popular, jazz, classical, world,
live recordings). Released under CC0. The project asks that work cite:

- Jordan B. L. Smith, J. Ashley Burgoyne, Ichiro Fujinaga, David De Roure, and
  J. Stephen Downie, "Design and creation of a large-scale database of
  structural annotations," ISMIR 2011.

https://github.com/DDMAL/salami-data-public

## Harmonix Set (MIT)

Beats, downbeats and functional segments for 912 Western pop tracks. Only
`dataset/segments`, `dataset/beats_and_downbeats` and `dataset/metadata.csv`
(genre column) were read. The separately licensed mel-spectrograms were not
downloaded. Please cite:

- Oriol Nieto et al., "The Harmonix Set: Beats, Downbeats, and Functional
  Segment Annotations of Western Popular Music," ISMIR 2019.

https://github.com/urinieto/harmonixset

```
MIT License

Copyright (c) 2019 Oriol Nieto

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## MusicBrainz (core data, CC0)

`data/musicbrainz_summary.json` aggregates release years and artist countries
for Harmonix Set tracks, looked up on MusicBrainz (https://musicbrainz.org/).
Only core data is used (recordings, release dates, artists, areas), which
MusicBrainz releases under CC0. Tags, genres and ratings are supplementary
data under CC BY-NC-SA 3.0 and are never fetched. Per-track lookups stay in
`data/raw/musicbrainz/` (gitignored).

## Wikidata (CC0)

`data/wikidata_genre_summary.json` aggregates genres (property P136) for
Billboard and Harmonix songs and their artists, from Wikidata
(https://www.wikidata.org/). Wikidata's structured data is released under
CC0. Per-song lookups stay in `data/raw/wikidata/` (gitignored).

## Genre life cycle (reference, not data)

Jennifer C. Lena and Richard A. Peterson, "Classification as Culture: Types
and Trajectories of Music Genres," *American Sociological Review* 73(5),
2008, pp. 697–718. Its Table 1 (the attributes of the Avant-garde,
Scene-based, Industry-based and Traditionalist genre types) is the basis for
any stage mapping here. The paper is not redistributed.

## FluidR3_GM SoundFont (MIT)

The sampled instruments (`spark_music/samples.py`) play FluidR3_GM.sf2, loaded
at render time from `data/raw/soundfonts/` (not committed). Renders contain
its samples.

    Copyright © 2000-2002, 2008 Frank Wen
    Copyright © 2008 Toby Smithe

Released under the MIT license: "Permission is hereby granted, free of charge,
to any person obtaining a copy of this software and associated documentation
files (the "Software"), to deal in the Software without restriction, including
without limitation the rights to use, copy, modify, merge, publish, distribute,
sublicense, and/or sell copies of the Software, and to permit persons to whom
the Software is furnished to do so, subject to the following conditions: The
above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software. THE SOFTWARE IS PROVIDED "AS
IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT
LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE
AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE
LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF
CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE
SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE."

Source: the Ubuntu/Debian `fluid-soundfont-gm` package (originally distributed
via musescore.org). Its README says the bank was built from public-domain
samples and the author's own recordings.
