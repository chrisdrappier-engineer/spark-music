"""Each rule of docs/provenance-rules.md (2026.2), as a test. Judged as of 2026
unless a test says otherwise: public domain up to 1930, estimates up to 1925,
contributors dead by 1955."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import provenance_rules as pr  # noqa: E402


def facts(**kw):
    """A clean route P file: 1890 edition, plain Public Domain tag, a full score."""
    x = {"desc": "Complete Score", "file": "x.pdf", "pages": 12, "publisher_info": "Leipzig: Peters, 1890.",
         "edition_year": 1890, "edition_estimated": False, "manuscript": False, "reprint": None,
         "copyright_tag": "Public Domain", "tag_kind": "pd", "licence": None, "urtext_note": False,
         "contributors": {}, "composer": "Brahms, Johannes", "period": "Romantic",
         "first_publication": None, "first_publication_year": None, "librettist": None, "made": None}
    x.update(kw)
    return x


def open_facts(**kw):
    """A clean route L file: a CC BY edition of Baroque music, typeset by its editor."""
    base = dict(tag_kind="open", licence="cc-by", copyright_tag="Creative Commons Attribution 4.0",
                publisher_info="Pierre Gouin", edition_year=None, composer="Handel, George Frideric",
                period="Baroque", contributors={"Editor": [{"name": "Pierre Gouin", "born": None, "died": None}]},
                made={"how": "typeset", "by": "editor", "uploader": "Pgouin", "date": "2020/1/1"})
    base.update(kw)
    return facts(**base)


def judge(x, year=2026):
    return pr.judge(x, year)


class Calendar(unittest.TestCase):
    def test_cutoffs_move_with_the_year(self):
        self.assertEqual(pr.pd_last_year(2026), 1930)
        self.assertEqual(pr.pd_last_year(2027), 1931)
        self.assertEqual(pr.estimate_last_year(2026), 1925)
        self.assertEqual(pr.contributor_last_death(2026), 1955)


class DateParsing(unittest.TestCase):
    def test_years(self):
        self.assertEqual(pr.year_of("Leipzig: Peters, 1926-27. Plate 1934."), 1927)
        self.assertIsNone(pr.year_of("Paris: Durand, n.d."))
        self.assertIsNone(pr.year_of("after 1920"))
        self.assertEqual(pr.year_of("Paris: Richault, n.d.[1859]. Plate 13393.R."), 1859)

    def test_estimates(self):
        for s in ("n.d.[1888]", "(ca.1850)", "c.1900", "Berlin, 1890?"):
            self.assertTrue(pr.is_estimate(s), s)
        self.assertFalse(pr.is_estimate("Leipzig: Peters, 1890. Plate 123."))

    def test_people(self):
        p = pr.people("Hans Jorgen Messerschmidt (b. 1944)")[0]
        self.assertEqual((p["born"], p["died"]), (1944, None))
        p = pr.people("Louisa T. Cragin (1837–1886), English text")[0]
        self.assertEqual((p["name"], p["died"]), ("Louisa T. Cragin", 1886))


class RouteP(unittest.TestCase):
    def test_clean_file_is_accepted(self):
        v = judge(facts())
        self.assertEqual((v["verdict"], v["route"]), ("accept", "P"))

    def test_r1_edition_after_cutoff(self):
        self.assertEqual(judge(facts(edition_year=1931))["reason"], "edition-after-cutoff")
        self.assertEqual(judge(facts(edition_year=1931), year=2027)["verdict"], "accept")

    def test_r2_undated_is_held(self):
        v = judge(facts(edition_year=None))
        self.assertEqual((v["verdict"], v["reason"]), ("hold", "edition-undated"))

    def test_r2_estimate_needs_five_years_margin(self):
        self.assertEqual(judge(facts(edition_year=1926, edition_estimated=True))["reason"],
                         "estimated-date-near-cutoff")
        self.assertEqual(judge(facts(edition_year=1925, edition_estimated=True))["verdict"], "accept")
        self.assertEqual(judge(facts(edition_year=1926))["verdict"], "accept")  # printed date: no margin

    def test_r3_reprints(self):
        late = {"text": "New York: Dover, 1973.", "year": 1973, "estimated": False}
        undated = {"text": "Leipzig: Zimmermann, n.d.", "year": None, "estimated": True}
        early = {"text": "London: Chester, 1917.", "year": 1917, "estimated": False}
        self.assertEqual(judge(facts(reprint=late))["reason"], "reprint-after-cutoff")
        self.assertEqual(judge(facts(reprint=undated))["reason"], "reprint-undated")
        self.assertEqual(judge(facts(reprint=early))["verdict"], "accept")

    def test_r4_manuscript(self):
        self.assertEqual(judge(facts(manuscript=True))["reason"], "manuscript")

    def test_r5_tag(self):
        self.assertEqual(judge(facts(tag_kind="pd-flagged"))["reason"], "not-public-domain-on-imslp")
        self.assertEqual(judge(facts(tag_kind="other"))["reason"], "licence-not-allowed")
        self.assertEqual(pr.licence_of("Public Domain - Non-PD US")[0], "pd-flagged")
        self.assertEqual(pr.licence_of("Public Domain\xa0 [ tag / del ]")[0], "pd")
        self.assertEqual(pr.licence_of("Creative Commons Attribution-NonCommercial 4.0")[0], "other")

    def test_section4_contributors(self):
        dead = {"Editor": [{"name": "A", "born": 1850, "died": 1920}]}
        recent = {"Translator": [{"name": "B", "born": 1890, "died": 1956}]}
        unknown = {"Translator": [{"name": "C", "born": None, "died": None}]}
        self.assertEqual(judge(facts(contributors=dead))["verdict"], "accept")
        self.assertEqual(judge(facts(contributors=recent))["reason"], "contributor-after-1955")
        self.assertEqual(judge(facts(contributors=recent), year=2027)["verdict"], "accept")
        self.assertEqual(judge(facts(contributors=unknown))["reason"], "contributor-dates-unknown")

    def test_section6_lifeplus70_flag(self):
        self.assertEqual(judge(facts())["lifeplus70"], "unknown")  # Romantic: composer dates unknown
        self.assertEqual(judge(facts(period="Baroque"))["lifeplus70"], "likely")


class Scope(unittest.TestCase):
    def test_scope_reasons(self):
        self.assertEqual(judge(facts(file="x.djvu"))["reason"], "not-pdf")
        self.assertEqual(judge(facts(pages=1))["reason"], "page-count")
        self.assertEqual(judge(facts(pages=81))["reason"], "page-count")
        self.assertEqual(judge(facts(desc="Title Page and Preface"))["reason"], "front-matter")
        self.assertEqual(judge(facts(desc="Violin I"))["reason"], "instrument-part")
        self.assertEqual(judge(facts(desc="Alto"))["reason"], "instrument-part")
        self.assertEqual(judge(facts(desc="Full Score (Violin and Piano)"))["verdict"], "accept")


class RouteL(unittest.TestCase):
    def test_clean_open_file_is_accepted(self):
        v = judge(open_facts())
        self.assertEqual((v["verdict"], v["route"], v["licence"], v["licensor"]),
                         ("accept", "L", "cc-by", "Pierre Gouin"))

    def test_l1_licences(self):
        self.assertEqual(pr.licence_of("Creative Commons Zero 1.0"), ("open", "cc0"))
        self.assertEqual(pr.licence_of("Public Domain (dedicated)"), ("open", "cc0"))
        self.assertEqual(pr.licence_of("Creative Commons Attribution-ShareAlike 3.0"), ("open", "cc-by-sa"))
        self.assertEqual(pr.licence_of("Performance Restricted Attribution-NonCommercial-NoDerivs 3.0")[0],
                         "other")

    def test_l2_licensor_must_be_tied_to_the_work(self):
        stranger = {"how": "typeset", "by": "Unknown", "uploader": "Nik1956", "date": "2009/1/4"}
        v = judge(open_facts(made=stranger, publisher_info="Nikolaos Giamalis", contributors={}))
        self.assertEqual((v["verdict"], v["reason"]), ("hold", "licensor-unverified"))
        self.assertEqual(judge(open_facts(made=None))["reason"], "licensor-unverified")

    def test_l2_user_name_containing_the_credited_name(self):
        own = {"how": "typeset", "by": "Unknown", "uploader": "Pwesenauer", "date": "2011/3/11"}
        v = judge(open_facts(made=own, publisher_info="Peter WesenAuer", contributors={},
                             composer="WesenAuer, Peter", period="Modern"))
        self.assertEqual((v["verdict"], v["licensor"]), ("accept", "Peter WesenAuer"))

    def test_l2_famous_surname_in_user_name_proves_nothing(self):
        fan = {"how": "typeset", "by": "Unknown", "uploader": "BachFan", "date": "2020/1/1"}
        v = judge(open_facts(made=fan, publisher_info="Leipzig: Breitkopf, 2020", contributors={},
                             composer="Bach, Johann Sebastian"))
        self.assertEqual(v["reason"], "licensor-unverified")

    def test_l2_composer_named_in_full(self):
        own = {"how": "typeset", "by": "Mark Alburger", "uploader": "Markalburger", "date": "2010/1/1"}
        v = judge(open_facts(made=own, contributors={}, publisher_info="", composer="Alburger, Mark",
                             period="Modern"))
        self.assertEqual((v["verdict"], v["licensor"]), ("accept", "Alburger, Mark"))

    def test_l3_underlying_music(self):
        romantic = open_facts(composer="Chopin, Frédéric", period="Romantic")
        self.assertEqual(judge(romantic)["reason"], "underlying-music-unclear")
        published = open_facts(composer="Chopin, Frédéric", period="Romantic",
                               first_publication="1833 – Paris: Schlesinger", first_publication_year=1833)
        self.assertEqual(judge(published)["verdict"], "accept")
        arranged = open_facts(contributors={
            "Editor": [{"name": "Nicholas Kontek", "born": None, "died": None}],
            "Arranger": [{"name": "Sergei Rachmaninoff", "born": 1873, "died": 1943}]},
            publisher_info="Nicholas Kontek, 2024.",
            made={"how": "typeset", "by": "editor", "uploader": "Nickkontek", "date": "2025/3/4"})
        self.assertEqual(judge(arranged)["reason"], "underlying-music-unclear")

    def test_l3_licensor_own_arrangement_is_fine(self):
        own = open_facts(contributors={"Arranger": [{"name": "Hans Jorgen Messerschmidt", "born": 1944,
                                                     "died": None}]},
                         publisher_info="Hans Jorgen Messerschmidt, 2019.", licence="cc0",
                         made={"how": "typeset", "by": "arranger", "uploader": "Messerman", "date": "2021/4/12"})
        self.assertEqual(judge(own)["verdict"], "accept")

    def test_scope_and_manuscript_apply_to_route_l(self):
        self.assertEqual(judge(open_facts(desc="Violin I"))["reason"], "instrument-part")
        self.assertEqual(judge(open_facts(manuscript=True))["reason"], "manuscript")


class PageParsing(unittest.TestCase):
    PAGE = ('<script>"wgCurRevisionId": 3258254,</script>'
            '<span id="IMSLP691133" class="we_file_first"> Complete Score * #691133 - 0.09MB, 8 pp. - '
            '0.0/10 - 128 × ⇩ - Messerman PDF typeset by arranger Messerman (2021/4/12) '
            '<a href="/wiki/File:PMLP1-Chaconne.pdf">x</a></span>'
            '<table class="we_edition_info"><tr><th>Arranger</th><td>Hans Jorgen Messerschmidt (b. 1944)</td>'
            '</tr><tr><th>Copyright</th><td>Creative Commons Zero 1.0</td></tr></table>'
            '<h2>General Information</h2> First Publication 1916 – Boston: Ditson Genre Categories Songs '
            'Composer Time Period Comp. Period Baroque Piece Style Baroque')

    def test_parse(self):
        p = pr.parse_work_page(self.PAGE)
        self.assertEqual(p["revision"], 3258254)
        self.assertEqual(p["period"], "Baroque")
        self.assertTrue(p["first_publication"].startswith("1916"))
        f = p["files"][0]
        self.assertEqual((f["imslp"], f["pages"], f["file"]), (691133, 8, "PMLP1-Chaconne.pdf"))
        self.assertEqual(f["made"], {"how": "typeset", "by": "arranger", "uploader": "Messerman",
                                     "date": "2021/4/12"})
        x = pr.file_facts(f, p, ["Capricornus, Samuel"])
        v = pr.judge(x, 2026)
        self.assertEqual((v["verdict"], v["licence"], v["licensor"]), ("accept", "cc0", "Hans Jorgen Messerschmidt"))


if __name__ == "__main__":
    unittest.main()
