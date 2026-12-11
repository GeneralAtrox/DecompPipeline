"""cfgsearch's work budget (SEARCH_WORK): the search stops trying layouts once lower() has read that many statements,
keeps the cheapest layout found so far, and that layout still runs as the gotos do (cfgcheck.differs). Under the budget
the layout is the one the unbudgeted search finds.

  py -3.12 -W error -m unittest discover -s targets/saturn_sh2/translator/tools -p "test_cfg*.py"
"""
import pathlib
import sys
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
from sh2translate import cfgsearch, cfgstruct  # noqa: E402
import cfgcheck  # noqa: E402

# a goto form whose first layout needs flags, so the search tries more (tests/test_own_translators.py HOP_TWICE: reduced
# from Dragon Force 2 0606fd30, statements and conditions made up)
BODY = """L_06000000:;
    if (c0) goto L_06000002;
L_06000002:;
    if (c0) goto L_06000004;
    x_ = 1u;
    goto L_06000006;
L_06000004:;
    if (c0) goto L_06000008;
    if (c3) goto L_0600000a;
    goto L_0600000c;
L_06000008:;
    if (c0) goto L_0600000e;
    if (c3) goto L_0600000a;
    goto L_06000010;
L_0600000a:;
    x_ = 2u;
L_06000010:;
    x_ = 3u;
L_0600000c:;
    goto L_06000006;
L_0600000e:;
    if (c0) goto L_06000012;
    goto L_06000000;
L_06000012:;
    x_ = 4u;
L_06000006:;
    x_ = 5u;
    x_ = 6u;
    x_ = 7u;
    return r0;""".splitlines()


class Budget(unittest.TestCase):
    def setUp(self):
        self.saved = cfgsearch.SEARCH_WORK, cfgsearch.attempt
        self.calls = 0
        real = cfgsearch.attempt

        def counted(*a):
            self.calls += 1
            return real(*a)
        cfgsearch.attempt = counted

    def tearDown(self):
        cfgsearch.SEARCH_WORK, cfgsearch.attempt = self.saved

    def layout(self, budget):
        cfgsearch.SEARCH_WORK = budget
        self.calls = 0
        out = cfgstruct.structure_cfg(BODY)
        self.assertIsNotNone(out)
        return out, self.calls

    def test_spent_budget_keeps_the_first_layout_and_it_runs_as_the_gotos(self):
        _, tries = self.layout(10 ** 15)
        self.assertGreater(tries, 1)           # the body makes the search try more than its first layout
        spent, one = self.layout(0)             # the first attempt spends the budget: nothing more is tried
        self.assertEqual(one, 1)
        self.assertIsNone(cfgcheck.differs(BODY, spent, 64))

    def test_under_the_budget_the_layout_is_unchanged(self):
        free, _ = self.layout(10 ** 15)
        self.assertEqual(self.layout(cfgsearch.SEARCH_WORK)[0], free)


if __name__ == "__main__":
    unittest.main()
