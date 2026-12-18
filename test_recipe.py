"""Offline recipe, selection and provenance checks (no user account)."""
import unittest
import recipe


class RecipeTest(unittest.TestCase):
    def plan(self, text="White ceramic cup on linen", **changes):
        defaults = dict(personal=False, moodboard="", stylize=None, raw=True,
                        weights=None, editing=False, settings={
                            "windows_personal": {"name": "Pinned", "code": "user01"},
                            "windows_board": {"name": "Board 1", "code": "board01"}})
        return recipe.prepare(text, "4:5", **{**defaults, **changes})

    def test_no_inheritance(self):
        plain = self.plan()
        self.assertEqual(plain["profile"], "Pinned")
        self.assertFalse(plain["board"])
        self.assertIn("--p user01", plain["line"])
        self.assertNotIn("--raw", self.plan(raw=False)["line"])

    def test_required_person_and_optional_board(self):
        self.assertEqual(self.plan(personal=True)["codes"], ["user01"])
        self.assertEqual(self.plan(moodboard="default")["codes"], ["user01", "board01"])
        self.assertEqual(self.plan("White ceramic vase --p board01")["codes"], ["user01", "board01"])
        self.assertEqual(self.plan(editing=True, personal=False)["codes"], ["user01"])
        with self.assertRaises(ValueError):
            self.plan(settings={})
        self.assertEqual(self.plan(personal=True, moodboard="default")["codes"], ["user01", "board01"])
        self.assertEqual(self.plan(moodboard="Board 2")["board"], "Board 2")

    def test_raw_code_pin(self):
        for params in ("--profile other", "--p user01 other", "--p user01::1 user01::2", "--p"):
            with self.subTest(params=params), self.assertRaises(ValueError):
                self.plan("White ceramic cup " + params)
        self.assertEqual(self.plan("White ceramic cup --p user01")["profile"], "Pinned")

    def test_weights_separate_from_stylize(self):
        plan = self.plan("White ceramic cup --p user01::7 board01::3 --s 230")
        self.assertEqual(plan["requested_mix"], [70, 30])
        self.assertEqual(plan["stylize"], 230)
        self.assertIsNone(self.plan(personal=True, moodboard="default")["requested_mix"])
        for pair in ([0,1], [1], [1,float('nan')], [1,100]):
            with self.assertRaises(ValueError):
                self.plan(weights=pair, personal=True, moodboard="default")

    def test_keep_safe_negatives(self):
        self.assertIn("--no text, logo", self.plan("White ceramic cup --no text, logo")["line"])
        for flags in ["--no logo --fast", "--no text --p other", "--no text\n--turbo",
                      "--edit https://example.org/x", "--p user01 --p other"]:
            with self.assertRaises(ValueError):
                self.plan("White ceramic cup " + flags)

    def test_sources_and_identity(self):
        job = "11111111-2222-3333-4444-555555555555"
        a, b = job+"#1", job+"#4"
        self.assertEqual(recipe.references([b])[0]["index"], 3)
        self.assertNotEqual(recipe.digest(recipe.references([a,b])), recipe.digest(recipe.references([b,a])))
        for group in ([],[a]*5,[job+"#0"],["https://example.org/file.png"], ["relative.png"]):
            with self.assertRaises(ValueError):
                recipe.references(group)

    def test_bounds(self):
        recipe.geometry([0.3,0.2,0.4,0.2],"")
        recipe.geometry(None,"1:1")
        for inputs in (([0,0,0,1],""),([0.5,0.5,1,1],""),([0,0,1,1],"16:9"),(None,"30:1")):
            with self.assertRaises(ValueError):
                recipe.geometry(*inputs)

    def test_stylize_and_flags(self):
        web = dict(windows_speed="Web", windows_personal={"name":"Pinned","code":"user01"})
        self.assertNotIn("--relax", self.plan(settings=web)["line"])
        self.assertIn("--relax", self.plan("Blue teapot --relax",settings=web)["line"])
        self.assertIn("--p user01", self.plan(settings=web, raw=False)["line"])
        self.assertIn("--s 0",self.plan(stylize=0)["line"])
        with self.assertRaises(ValueError):
            self.plan("White ceramic cup --s 200",stylize=20)
        with self.assertRaises(ValueError):
            self.plan("White ceramic cup --fast")
