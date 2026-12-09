# Public listening site: sketch

Status: sketch for discussion (2026-12-09). Nothing here is built.

**This site is the web player, grown up, not a second site.** The player we
already have (`spark_music/web.py`, `spark_music/player/`) and the
[taste-data](taste-data.md) design were written for one listener, the user.
The user has no needs that other listeners don't, so there is one
interface and one set of features for everyone. The user is a listener like
any other: the same consent, the same pages, the same log. Everything in
taste-data.md (ratings at several levels, reasons, branching, edits, the
user's own genres) becomes something any listener can do. The A/B loop
below is the entry point that suits a stranger's first visit, not a
separate product.

Mockup of the pages: [mockups/listening-site.html](mockups/listening-site.html).

## Why

- **Preference is the gap.** The public-domain scores teach the model what
  music *is*. Nothing teaches it what people *like*. Opening the player to
  everyone turns one person's answer into many people's.
- **Clean by construction.** Every judgement is given directly, with consent,
  under terms that allow training and release. That keeps the
  [release rule](../README.md) intact.
- **It drives the Spark.** Judgements train a small preference model, and the
  preference model steers fine-tuning of the generator (DPO), which is heavy
  work for the Spark. Better clips then go back to the site: a flywheel.
- **Who prefers what.** Optional profile answers plus each listener's own
  choices let one model answer "what do people like" for any group, or for
  one person, instead of fixing on a single average.

## What a visitor does

1. **Lands.** One line on what this is: "Music written by a small AI trained
   only on public-domain scores. Help it learn what people like." Then a
   Start button. No sign-up.
2. **Agrees.** A short consent screen, plain words, one checkbox (see
   Consent). 18+ only: a yes/no age question, no date of birth.
3. **Listens and picks.** The core loop, below. This is 95% of the time on
   the site.
4. **Gets asked about themselves, once, after 10 picks.** Optional, skippable,
   six questions or fewer (see Profile). Asking after 10 picks, not at the
   start, means people already care about the result.
5. **Sees their taste.** After 20 picks, and growing as they go: "Your
   picks lean toward slow, minor-key, sparse textures", "closest to people
   who…", the clips they liked most, downloadable. This is what they get
   back, so it has to be good. It is the iNaturalist pattern: the site is
   worth using for its own sake, and the data is the by-product.

## The core loop: one comparison

- **Two clips, A and B, 20–30 s each**, same lineup and render take, matched
  loudness, so the choice is about the music, not the sound.
- **Pairs come in three kinds**, mixed:
  - *Different pieces, same request* (era, lineup, tempo band): the
    simplest kind, buildable from today's batches.
  - *Siblings*: the same opening, then two different continuations. The
    taste note calls these the cleanest comparisons. The listener hears the
    shared 8 bars once, then A's and B's continuations.
  - *Checks*, about 1 in 15: a repeated earlier pair (is this listener
    consistent?) or a clearly lopsided pair (a real public-domain excerpt
    against a degenerate loop). They weigh listeners; they are never shown
    as tests.
- **Answers**: A, B, "about the same", "both bad". The last two are data,
  not failures; "both bad" is especially useful for the generator.
- **Optional one-tap reasons** after the pick: catchy melody, beautiful
  harmony, good rhythm, interesting, boring, repetitive, wandering, harsh.
  Same list as the taste note's `reason` kind, so the two datasets line up.
- **Must hear at least 10 s of each** before the buttons unlock. Skipping
  ahead is allowed and recorded.
- **Blind**: no era, composer or model labels on clips. Labels shift
  judgements toward the label.
- Pace: about a minute per comparison, so roughly 60 per listener-hour.
  10,000 comparisons is about 170 listener-hours.

## Profile (optional)

Few questions, each with "prefer not to say":

| question | answers | why |
|---|---|---|
| age band | 18–24, 25–34, … 65+ | taste shifts with age |
| country | list | culture; reweighting to population |
| musical training | none, some lessons, years of study, professional | strongest known predictor of how people hear structure |
| how often you listen to classical | never … daily | familiarity with the style |
| what you mostly listen to | pick up to 3 genres | context for taste vectors |
| do you play an instrument | which | optional |

**Not asked:** race, ethnicity, religion, health, gender identity, sexual
orientation, politics, exact location, name, email. Those are "sensitive"
categories under GDPR and California law, and they aren't needed.

## Identity

- An anonymous **listener id** in the browser (localStorage). Clearing it
  means a new listener. That's acceptable.
- Later, optional: a passkey to carry one id across devices. Never an email
  requirement.
- No IP addresses stored. Rate limiting uses a hash of the IP with a salt
  that changes daily, then forgotten.

## Consent and terms

Plain language, one screen, one checkbox. A lawyer should read it before
launch. It says:

- Your choices and answers will be used to train music models, which may be
  released publicly, including commercially.
- You give your judgements under **CC0** (no rights kept), so models built
  from them carry no strings.
- Profile answers are optional and are never released row by row (see
  Release).
- You can delete everything tied to your listener id, from a link on the
  page. Deletion applies to future dataset snapshots; models already trained
  are not retrained.
- You're 18 or older.

## Data

**One log for everyone**: the taste log (`data/taste/events.jsonl`) gains a
`listener` field on every event. The user's existing events become one
listener's history (they consent like anyone else, and their past events
are kept). Compendia (taste-data.md's user-defined genres) belong to the
listener who makes them.

New event types (the rest reuse the taste schema):

```json
{"t": "...", "type": "listener.consent", "listener": "l_9c1e", "terms": "v1", "adult": true}
{"t": "...", "type": "listener.profile", "listener": "l_9c1e", "age": "35-44", "country": "US", "training": "some", "classical": "monthly", "genres": ["rock", "folk"]}
{"t": "...", "type": "pair.shown", "listener": "l_9c1e", "pair": "p_77", "a": "clip_12", "b": "clip_40", "kind": "sibling", "order": "ab"}
{"t": "...", "type": "playback", "listener": "l_9c1e", "clip": "clip_12", "event": "ended", "at": 24.1}
{"t": "...", "type": "rating.choice", "listener": "l_9c1e", "pair": "p_77", "pick": "b", "ms": 61200}
{"t": "...", "type": "rating.reason", "listener": "l_9c1e", "pair": "p_77", "tags": ["catchy melody"]}
{"t": "...", "type": "listener.delete", "listener": "l_9c1e"}
```

Every clip carries its `ref` (checkpoint, seed, controls, bars, sha1), as
player renders do now, so each judgement ties back to reproducible music.

## Models it feeds

1. **Preference model.** Predicts P(A beats B) from the two clips' token
   sequences plus who is listening. Who is listening = profile answers
   (when given) plus a learned **taste vector** per listener (from their own
   picks). Profile answers do most of the work for a new listener; the taste
   vector takes over after 20–30 picks. Standard Bradley–Terry form, small.
2. **Embeddings come from our own model.** The preference model reads the
   generator's own hidden states, not a pretrained audio or music encoder
   trained on scraped data, so the release chain stays clean.
3. **Reweighting.** Visitors won't match any population. Profile answers let
   us reweight to, say, US census age bands when we want "the general
   public", or not reweight at all.
4. **Fine-tuning the generator** (the Spark's part): DPO on preferred vs.
   rejected clips, or on samples ranked by the preference model, for a
   group or for everyone. Then new clips go back on the site.
5. **Choosing pairs** (later): show pairs where the preference model is least
   sure, so each pick teaches the most.

## Release

- Free to release: trained preference models; generator fine-tunes; the
  aggregate statistics ("people over 55 preferred slower tempos by…").
- Raw judgements: releasable with listener ids and *without* profile
  answers.
- Raw judgements with profile answers: only for profile combinations shared
  by at least 10 listeners (k-anonymity), coarsened otherwise, or not at
  all. A rare combination plus a trail of picks can identify a person.

## Where it runs

The Spark is at home behind Tailscale and will often be busy training. The
site should not depend on it:

```
 visitors ──► static site + clips (CDN, object storage)
          └─► event collector (small serverless function) ──► event log
                                                                 │
 Spark ◄── pulls new events on a timer ◄─────────────────────────┘
 Spark ──► generates and renders new clip batches ──► uploads to storage
```

- **Clips**: Opus at ~96 kbps, about 300 KB per 25 s clip. 10,000 comparisons
  ≈ 6 GB served. Object storage with free egress (e.g. Cloudflare R2) costs
  almost nothing at this scale.
- **Collector**: a tiny function that validates events (the same rules as
  `spark_music/taste.py`), appends them to storage, and rate-limits.
- **The Spark** syncs events down and clip batches up. It is never exposed to
  the internet, and the site stays up during training runs.
- Rejected: Tailscale Funnel from the Spark. Simplest, but it exposes the home
  machine, and the site would go down with every training run.

## Abuse and quality

- Minimum listening time before picks unlock; rate limit per listener and per
  hashed IP.
- Check pairs give each listener a reliability weight; unreliable listeners
  are down-weighted, not banned.
- No third-party CAPTCHA (it sends visitors' data elsewhere). A small
  self-hosted proof-of-work check if bots show up.

## Collection metrics

A page that reads the same log and shows how collection is going: picks
per day, listeners, listener-hours, consistency on check pairs, picks per
profile group (and which groups are too thin to learn from), and where
visitors drop off (consent, profile, after N picks). Every listener can
see it, the user included.

## Phases

| | what | needs |
|---|---|---|
| 0 | the existing player gains listener ids, consent and an A/B view; the user is its first listener | changes to the player (owned by the player session) |
| 1 | the player goes public: landing, profile, delete link, collection metrics page, hosted off the Spark | clip export (Opus, loudness match), collector, hosting, terms reviewed |
| 2 | sibling pairs, reasons, "your taste" page | generating siblings; portraits from `analysis.py` |
| 3 | preference model, first DPO fine-tune, new batches back on the site | a few thousand picks |
| 4 | pair choice by uncertainty; per-group and per-listener generation | phase 3 working |

Phase 0 tests the hardest unknown cheaply: are 25 s clips long enough to
judge, and do picks stay consistent?

## Open questions

- Name and domain.
- CC0 for contributions, or CC BY with an aggregate credit?
- Phase 1 with solo piano only, or mixed lineups from the start?
- Should the "your taste" page compare a listener with groups ("people with
  years of training pick like you")? It's engaging, but it needs enough
  listeners per group first.
- How are visitors found: music forums, classical communities, a post about
  the clean-IP model itself?
